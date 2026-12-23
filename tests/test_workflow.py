import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import auth, images, listings, main, plans
from backend.history import history_db, history_partition

CLIENT = TestClient(main.app)
DETAILS = {"category": "هدفون", "model": "مدل الف", "condition": "used"}
LISTING = {"title": "هدفون دست‌دوم", "description": "یک هدفون دست‌دوم برای فروش عرضه می‌شود."}
PRICE = {"min_toman": 1000, "max_toman": 2000, "confidence": "low", "basis": "وضعیت کالا"}
SAMPLE = Path(__file__).resolve().parents[1] / "web" / "public" / "sample-headphones.jpg"


CREDENTIALS = {"username": "studio-owner", "password": "workflow-test-password"}


@pytest.fixture(autouse=True)
def authenticated_studio(monkeypatch, tmp_path):
    monkeypatch.setenv("LISTING_HISTORY_DB", str(tmp_path / "history.sqlite3"))
    monkeypatch.delenv("STUDIO_PASSWORD", raising=False)
    auth.attempts.clear()
    assert CLIENT.post("/api/auth/register", json=CREDENTIALS).status_code == 204
    yield
    CLIENT.post("/api/auth/logout")


def upload(data=None, path="/api/listings", details=DETAILS):
    return CLIENT.post(
        path,
        files={"image": ("product.jpg", SAMPLE.read_bytes() if data is None else data)},
        data={"details": json.dumps(details)},
    )


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_supported_formats_and_demo(monkeypatch, kind):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    image = Image.new("RGB", (48, 32), "red")
    response = upload(images.encode(image, kind))
    assert response.status_code == 200
    assert response.json()["demo"]
    assert "دست‌دوم" in response.json()["description"]


@pytest.mark.parametrize("data", [b"", b"not an image"])
def test_invalid_upload_rejected(data):
    assert upload(data).status_code == 422


def test_upload_limit():
    assert upload(b"x" * (images.MAX_BYTES + 1)).status_code == 413


def test_no_key_does_not_send(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert CLIENT.get("/api/status").json() == {"mode": "groq", "ready": False}
    assert upload().status_code == 503


def test_groq_packet_ignores_provider_price(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    original_client = httpx.Client

    def handle(request):
        payload = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer test-only"
        assert request.url.host == "api.groq.com"
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["messages"][1]["content"][1]["image_url"]["url"].startswith(
            "data:image/jpeg;base64,"
        )
        content = json.dumps({"visual_features": ["black"], "price": PRICE})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(
        listings.httpx,
        "Client",
        lambda **kwargs: original_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    response = upload()
    assert response.status_code == 200
    assert response.json()["features"] == ["رنگ مشکی"]
    assert "price" not in response.json()
    assert response.json()["missing_information"]


def test_transform_limits_ai_dimensions_and_strips_metadata():
    original = Image.new("RGB", (1900, 200), "red")
    exif = Image.Exif()
    exif[274] = 6
    data = images.encode(original, "JPEG", exif=exif)
    decoded = images.decode(data)
    assert decoded.size == (200, 1900)
    with Image.open(BytesIO(images.vision_jpeg(decoded))) as normalized:
        assert max(normalized.size) == 1600
        assert not normalized.getexif()


@pytest.mark.skipif(os.getenv("TEST_REAL_REMBG") != "1", reason="opt-in CPU model integration")
def test_studio_with_real_model():
    response = upload(path="/api/studio")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    with Image.open(BytesIO(response.content)) as output:
        assert output.size == (800, 800)
        assert output.getpixel((0, 0)) == (245, 244, 239)
        assert output.getbbox() is not None
        assert len(output.getcolors(800 * 800)) > 100


def test_seller_identity_and_notes_control_listing_copy():
    seller = listings.Seller(
        category="کیف لپ‌تاپ",
        brand="CAT",
        model="C33835XL",
        condition="used",
        notes="بند اصلی همراه کیف است.",
    )
    result = listings.normalize(
        {
            "title": "کیف لپی کارپتکتر",
            "description": "جعبه و کابل همراه محصول است و قیمت تعیین نشده است.",
            "features": ["فوم داخلی", "جعبه و کابل"],
            "visual_features": ["black", "zippered_pocket", "cable", "black"],
            "questions": ["شرایط بازگشت کالا چگونه است؟"],
            "price": None,
        },
        seller,
    )

    assert result["title"] == "کیف لپ‌تاپ CAT C33835XL دست‌دوم"
    assert result["description"] == (
        "کیف لپ‌تاپ CAT C33835XL به‌صورت دست‌دوم برای فروش عرضه می‌شود.\n"
        "رنگ ظاهری کالا در عکس مشکی است.\nبند اصلی همراه کیف است."
    )
    assert result["features"] == ["رنگ مشکی", "جیب زیپ‌دار"]
    assert result["missing_information"] == []


def test_sqlite_history_migration_edit_and_delete(monkeypatch, tmp_path):
    monkeypatch.setenv("LISTING_HISTORY_DB", str(tmp_path / "history.sqlite3"))
    item = {
        "id": "be559ac5-e5ac-4e26-aa1a-ec08a9541b47",
        "createdAt": 1770000000000,
        "title": "آگهی قبلی",
        "description": "متن",
        "featureText": "",
        "questions": ["برند یا مدل کالا چیست؟"],
        "reference_price_toman": 2000000,
    }
    url = "/api/history"
    assert CLIENT.post(url, json=[item]).status_code == 204
    assert (
        CLIENT.patch(f"{url}/{item['id']}", json={"field": "title", "value": "ویرایش"}).status_code
        == 204
    )
    assert CLIENT.post(url, json=[item]).status_code == 204
    saved = CLIENT.get(url).json()
    assert len(saved) == 1
    assert saved[0]["title"] == "ویرایش"
    assert CLIENT.delete(f"{url}/{item['id']}").status_code == 204
    assert CLIENT.post(url, json=[item]).status_code == 204
    assert CLIENT.get(url).json() == []


def test_history_form_and_photos_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("LISTING_HISTORY_DB", str(tmp_path / "history.sqlite3"))
    url = "/api/history"
    item = {
        "id": "be559ac5-e5ac-4e26-aa1a-ec08a9541b47",
        "createdAt": 1770000000000,
        "title": "عنوان",
        "description": "متن",
        "featureText": "",
        "questions": ["برند یا مدل کالا چیست؟"],
        "reference_price_toman": 2000000,
        "details": {
            **DETAILS,
            "brand": "Sony",
            "city": "تهران",
            "notes": " جعبه همراه کالا است ",
        },
    }
    original = SAMPLE.read_bytes()
    studio = images.encode(Image.new("RGB", (32, 32), "white"))
    record = f"{url}/{item['id']}"
    request = {
        "data": {"record": json.dumps(item)},
        "files": {"original": ("original.jpg", original)},
    }
    assert CLIENT.post(f"{url}/with-photos", **request).status_code == 204
    assert (
        CLIENT.put(f"{record}/studio", files={"photo": ("studio.png", studio)}).status_code == 204
    )
    assert CLIENT.post(f"{url}/with-photos", **request).status_code == 204

    with TestClient(main.app, cookies=dict(CLIENT.cookies)) as fresh:
        (saved,) = fresh.get(url).json()
        assert "reference_price_toman" not in saved
        assert "questions" not in saved
        assert saved["details"] == {**item["details"], "categoryGroup": "", "categoryType": ""}
        assert saved["hasImage"] and saved["hasStudio"]
        for kind, content, media in (
            ("original", original, "image/jpeg"),
            ("studio", studio, "image/png"),
        ):
            response = fresh.get(f"{record}/photos/{kind}")
            assert response.content == content
            assert response.headers["content-type"] == media
        assert fresh.delete(record).status_code == 204
        assert fresh.post(f"{url}/with-photos", **request).status_code == 204
        assert fresh.get(url).json() == []
        assert fresh.get(f"{record}/photos/original").status_code == 404
        assert fresh.get(f"{record}/photos/studio").status_code == 404


def test_listing_requires_category_and_explicit_condition(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    assert upload(details={"category": "  ", "condition": "used"}).status_code == 422
    assert upload(details={"category": "صندلی"}).status_code == 422
    assert upload(details={"category": "صندلی", "condition": ""}).status_code == 422
    assert upload(details={"category": "صندلی", "condition": "unknown"}).status_code == 200


def test_rejects_punctuation_category_and_validates_photos_on_upload(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    assert upload(details={**DETAILS, "category": "؟؟؟ 123"}).status_code == 422
    assert upload(details={**DETAILS, "model": "C3385XL"}).status_code == 200
    assert upload(b"not an image", path="/api/images/validate").status_code == 422
    assert upload(path="/api/images/validate").status_code == 204


def test_local_provider_analyzes_photo_without_market_price(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "ollama")

    original_post = httpx.Client.post

    def mock_chat(self, url, **kwargs):
        if str(url) != "http://127.0.0.1:11434/api/chat":
            return original_post(self, url, **kwargs)

        payload = kwargs["json"]
        assert payload["model"] == "qwen2.5vl:3b"
        assert payload["messages"][1]["images"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": '{"visual_features":["blue"],"photo_mismatch":true}'}},
        )

    monkeypatch.setattr(httpx.Client, "post", mock_chat)
    result = upload().json()
    # A mismatched photo is not evidence about the seller's product.
    assert result["features"] == []
    assert result["photo_mismatch"] is True


def test_studio_requires_a_valid_account_session(monkeypatch):
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "1")
    with history_db(registry=True) as db:
        plans.tables(db)
        db.execute(
            "INSERT INTO guests VALUES (1, ?)", (hashlib.sha256(b"legacy-guest").hexdigest(),)
        )
    with TestClient(main.app, cookies={plans.COOKIE: "legacy-guest"}) as visitor:
        session = visitor.get("/api/auth/session")
        assert session.json() == {"authenticated": False}
        assert "set-cookie" not in session.headers
        for kind in ("listing", "studio"):
            assert generate_for(visitor, kind).status_code == 401
        assert (
            visitor.post(
                "/api/images/validate", files={"image": ("sample.jpg", SAMPLE.read_bytes())}
            ).status_code
            == 401
        )
        assert visitor.get("/api/status").status_code == 401
        assert visitor.get("/api/history").status_code == 401
        assert visitor.post("/api/history", json=[]).status_code == 401
        assert visitor.post("/api/demo-orders").status_code == 401
        assert visitor.post("/api/auth/register", json=CREDENTIALS).status_code == 409
        assert (
            visitor.post(
                "/api/auth/login", json={**CREDENTIALS, "password": "wrong-password"}
            ).status_code
            == 401
        )
        username = CREDENTIALS["username"].title()
        login = visitor.post("/api/auth/login", json={**CREDENTIALS, "username": username})
        assert login.status_code == 204
        assert "httponly" in login.headers["set-cookie"].lower()
        session = visitor.get("/api/auth/session").json()
        assert session["authenticated"] is True
        assert session["username"] == username
        assert visitor.get("/api/status").status_code == 200
        assert visitor.post("/api/auth/logout").status_code == 204
        assert visitor.get("/api/auth/session").json() == {"authenticated": False}
        assert visitor.get("/api/history").status_code == 401


def test_other_account_has_separate_history():
    with TestClient(main.app) as visitor:
        assert (
            visitor.post(
                "/api/auth/register", json={**CREDENTIALS, "username": "other"}
            ).status_code
            == 204
        )
        item = {
            "id": "cb0ea4b8-2025-4476-b9cc-ccc17baab134",
            "createdAt": 1,
            "title": "test",
            "description": "description",
            "featureText": "",
        }
        assert CLIENT.post("/api/history", json=[item]).status_code == 204
        assert CLIENT.get("/api/history").json()[0]["id"] == item["id"]
        assert visitor.get("/api/history").json() == []


def generate_for(client, kind, photo=None):
    return client.post(
        "/api/listings" if kind == "listing" else "/api/studio",
        files={"image": ("product.jpg", SAMPLE.read_bytes() if photo is None else photo)},
        data={"details": json.dumps(DETAILS)} if kind == "listing" else None,
    )


def remaining_quotas(client):
    return {
        kind: quota["remaining"]
        for kind, quota in client.get("/api/auth/session").json()["quotas"].items()
    }


@pytest.mark.parametrize("first, second", [("listing", "studio"), ("studio", "listing")])
def test_generation_quotas_are_independent(monkeypatch, first, second):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    monkeypatch.setattr(main, "studio_png", lambda _: b"png")

    header = main.OTHER_QUOTA_REMAINING
    for kind, other_remaining in ((first, "3"), (second, "0")):
        for index in range(3):
            response = generate_for(CLIENT, kind)
            assert response.status_code == 200
            assert response.headers.get(header) == (other_remaining if index == 2 else None)
        rejected = generate_for(CLIENT, kind)
        assert rejected.status_code == 403
        assert header not in rejected.headers
        if kind == first:
            assert remaining_quotas(CLIENT) == {first: 0, second: 3}

    quotas = CLIENT.get("/api/auth/session").json()["quotas"]
    for quota in quotas.values():
        assert quota["remaining"] == 0
        assert len(quota["usage"]) == 3
    assert all(entry["title"] for entry in quotas["listing"]["usage"])
    assert all(entry["title"] is None for entry in quotas["studio"]["usage"])


def test_failed_generation_does_not_consume_quota(monkeypatch, caplog):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    for kind in ("listing", "studio"):
        assert generate_for(CLIENT, kind, b"invalid").status_code == 422

    def unavailable(_):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(main, "studio_png", unavailable)
    studio_failure = generate_for(CLIENT, "studio")
    assert studio_failure.status_code == 503
    assert "model unavailable" not in studio_failure.text
    assert any(
        record.name == main.__name__
        and record.getMessage() == "Studio image processing failed"
        and record.exc_info is not None
        for record in caplog.records
    )
    assert main.OTHER_QUOTA_REMAINING not in studio_failure.headers
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    listing_failure = generate_for(CLIENT, "listing")
    assert listing_failure.status_code == 503
    assert main.OTHER_QUOTA_REMAINING not in listing_failure.headers

    quotas = CLIENT.get("/api/auth/session").json()["quotas"]
    assert quotas == {
        "listing": {"limit": 3, "remaining": 3, "usage": []},
        "studio": {"limit": 3, "remaining": 3, "usage": []},
    }


def test_legacy_account_generation_records_count_as_listing_usage():
    now = plans.time.time()
    with history_db(registry=True) as db:
        db.execute("""CREATE TABLE generations
                   (id TEXT PRIMARY KEY, guest INTEGER, account INTEGER, created REAL, pending INTEGER)""")
        db.executemany(
            "INSERT INTO generations VALUES (?,1,?,?,0)",
            [
                ("current", 1, now - 60),
                ("old", 1, now - plans.MONTH - 60),
                ("guest", None, now - 60),
            ],
        )
        db.execute("CREATE TABLE generation_titles (id TEXT PRIMARY KEY, title TEXT)")
        db.execute("INSERT INTO generation_titles VALUES ('current', 'Previous listing')")

    quotas = CLIENT.get("/api/auth/session").json()["quotas"]
    assert quotas["listing"]["remaining"] == 2
    assert quotas["listing"]["usage"] == [{"time": now - 60, "title": "Previous listing"}]
    assert quotas["studio"] == {"limit": 3, "remaining": 3, "usage": []}


def test_account_allowances_persist_across_browsers_and_logins_until_subscription(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    monkeypatch.setattr(main, "studio_png", lambda _: b"png")
    with TestClient(main.app) as first_browser:
        buyer = {**CREDENTIALS, "username": "buyer"}
        assert first_browser.post("/api/auth/register", json=buyer).status_code == 204
        assert remaining_quotas(first_browser) == {"listing": 3, "studio": 3}
        for kind in ("listing", "studio"):
            for _ in range(3):
                assert generate_for(first_browser, kind).status_code == 200
            assert generate_for(first_browser, kind).status_code == 403
        assert first_browser.post("/api/auth/logout").status_code == 204
        assert first_browser.post("/api/auth/login", json=buyer).status_code == 204
        assert remaining_quotas(first_browser) == {"listing": 0, "studio": 0}

    with TestClient(main.app) as buyer_browser:
        assert buyer_browser.post("/api/auth/login", json=buyer).status_code == 204
        state = buyer_browser.get("/api/auth/session").json()
        assert remaining_quotas(buyer_browser) == {"listing": 0, "studio": 0}
        for kind in ("listing", "studio"):
            assert len(state["quotas"][kind]["usage"]) == 3
            assert generate_for(buyer_browser, kind).status_code == 403

        with history_db(registry=True) as db:
            db.execute(
                "INSERT INTO subscriptions VALUES (?,?)",
                (state["accountId"], plans.time.time() + 86400),
            )
        assert buyer_browser.get("/api/auth/session").json()["paid"]
        for kind in ("listing", "studio"):
            for _ in range(4):
                response = generate_for(buyer_browser, kind)
                assert response.status_code == 200
                assert main.OTHER_QUOTA_REMAINING not in response.headers
        paid_quotas = buyer_browser.get("/api/auth/session").json()["quotas"]
        assert paid_quotas == state["quotas"]


def test_concurrent_generations_cannot_exceed_either_quota(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    monkeypatch.setattr(main, "studio_png", lambda _: b"png")
    for kind in ("listing", "studio"):
        for _ in range(2):
            assert generate_for(CLIENT, kind).status_code == 200

    started = {kind: Event() for kind in ("listing", "studio")}
    release = Event()
    demo_listing = main.demo_listing

    def wait_for_release(kind):
        started[kind].set()
        assert release.wait(timeout=10)

    def slow_listing(seller):
        wait_for_release("listing")
        return demo_listing(seller)

    def slow_studio(_):
        wait_for_release("studio")
        return b"png"

    monkeypatch.setattr(main, "demo_listing", slow_listing)
    monkeypatch.setattr(main, "studio_png", slow_studio)
    with ThreadPoolExecutor(max_workers=2) as pool:
        running = [pool.submit(generate_for, CLIENT, kind) for kind in started]
        try:
            assert all(event.wait(timeout=10) for event in started.values())
            for kind in started:
                assert generate_for(CLIENT, kind).status_code == 403
        finally:
            release.set()
        assert [response.result().status_code for response in running] == [200, 200]
    assert remaining_quotas(CLIENT) == {"listing": 0, "studio": 0}


def test_existing_guest_history_requires_login_and_matching_guest_cookie():
    guest_id = 1
    item = {
        "id": "cb0ea4b8-2025-4476-b9cc-ccc17baab134",
        "createdAt": 1,
        "title": "guest",
        "description": "saved listing",
        "featureText": "",
        "hasImage": True,
    }
    photo = SAMPLE.read_bytes()
    with history_db(registry=True) as db:
        plans.tables(db)
        db.execute(
            "INSERT INTO guests VALUES (?, ?)",
            (guest_id, hashlib.sha256(b"legacy-guest").hexdigest()),
        )
        db.executemany(
            "INSERT INTO generations (id, guest, created, pending, kind) VALUES (?, ?, ?, 0, ?)",
            [(kind, guest_id, plans.time.time(), kind) for kind in ("listing", "studio")],
        )
    token = history_partition.set(-guest_id)
    try:
        with history_db() as db:
            db.execute(
                "INSERT INTO listing_history VALUES (?, ?, ?)",
                (item["id"], item["createdAt"], json.dumps(item)),
            )
            db.execute(
                "INSERT INTO listing_photos VALUES (?, 'original', ?, 'image/jpeg')",
                (item["id"], photo),
            )
    finally:
        history_partition.reset(token)

    with TestClient(main.app) as browser:
        assert browser.post("/api/auth/login", json=CREDENTIALS).status_code == 204
        assert browser.get("/api/auth/session").json()["guestHistoryCount"] == 0
        assert browser.post("/api/auth/import-guest-history").json()["moved"] == 0

    with TestClient(main.app, cookies={plans.COOKIE: "legacy-guest"}) as browser:
        assert browser.post("/api/auth/import-guest-history").status_code == 401
        assert browser.post("/api/auth/login", json=CREDENTIALS).status_code == 204
        assert browser.get("/api/auth/session").json()["guestHistoryCount"] == 1
        assert browser.post("/api/auth/import-guest-history").json()["moved"] == 1
        assert browser.post("/api/auth/import-guest-history").json()["moved"] == 0
        assert browser.get("/api/history").json()[0]["id"] == item["id"]
        assert browser.get(f"/api/history/{item['id']}/photos/original").content == photo
        assert remaining_quotas(browser) == {"listing": 3, "studio": 3}


def test_demo_order_lifecycle(monkeypatch):
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "1")

    def order():
        return "/api/demo-orders/" + CLIENT.post("/api/demo-orders").json()["id"]

    cancelled = order()
    assert CLIENT.post(cancelled + "/cancel").json()["status"] == "cancelled"
    assert CLIENT.post(cancelled + "/pay").json()["status"] == "cancelled"
    first = order()
    receipt = CLIENT.post(first + "/pay").json()
    assert receipt["amount"] == 99000
    assert CLIENT.get(first).json() == CLIENT.post(first + "/pay").json() == receipt
    renewed = CLIENT.post(order() + "/pay").json()
    assert renewed["until"] == receipt["until"] + 30 * 86400
    assert CLIENT.get("/api/auth/session").json()["paid"]
    monkeypatch.delenv("STUDIO_DEMO_CHECKOUT")
    assert not CLIENT.get("/api/auth/session").json()["paid"]
    assert CLIENT.post("/api/demo-orders").status_code == 404


def test_avatar_is_private_and_persists_across_login():
    path = "/api/auth/avatar"
    assert CLIENT.get(path).status_code == 204
    assert CLIENT.put(path, files={"image": ("bad.png", b"invalid")}).status_code == 422
    uploaded = CLIENT.put(path, files={"image": ("avatar.jpg", SAMPLE.read_bytes())})
    assert uploaded.status_code == 200
    assert uploaded.headers["cache-control"] == "no-store"
    with Image.open(BytesIO(uploaded.content)) as avatar:
        assert avatar.format == "PNG"
        assert avatar.size == (192, 192)

    with TestClient(main.app) as other:
        assert other.get(path).status_code == 401
        assert (
            other.put(path, files={"image": ("avatar.jpg", SAMPLE.read_bytes())}).status_code == 401
        )
        assert (
            other.post(
                "/api/auth/register", json={**CREDENTIALS, "username": "other-owner"}
            ).status_code
            == 204
        )
        assert other.get(path).status_code == 204

    assert CLIENT.post("/api/auth/logout").status_code == 204
    assert CLIENT.post("/api/auth/login", json=CREDENTIALS).status_code == 204
    assert CLIENT.get(path).content == uploaded.content


def test_admin_reports_require_configured_account(monkeypatch):
    monkeypatch.delenv("STUDIO_ADMIN_ACCOUNT_ID", raising=False)
    path = "/api/admin/accounts"
    assert TestClient(main.app).get(path).status_code == 401
    assert CLIENT.get(path).status_code == 403
    session = CLIENT.get("/api/auth/session").json()
    assert session["isAdmin"] is False
    account = session["accountId"]
    monkeypatch.setenv("STUDIO_ADMIN_ACCOUNT_ID", str(account))
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "1")
    assert CLIENT.get("/api/auth/session").json()["isAdmin"] is True

    response = CLIENT.get(path, params={"q": "OWNER"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["accounts"] == [
        {"id": account, "username": CREDENTIALS["username"], "hasAvatar": False, "status": "free"}
    ]
    assert CLIENT.get(path, params={"q": "%"}).json()["accounts"] == []
    assert CLIENT.get(f"{path}/999").status_code == 404

    key = plans.reserve(account, "listing")
    plans.finish(key, True, "هدفون")
    order = CLIENT.post("/api/demo-orders").json()["id"]
    assert CLIENT.post(f"/api/demo-orders/{order}/pay").status_code == 200
    report = CLIENT.get(f"{path}/{account}").json()
    assert report["paid"] is True
    assert report["orders"][0]["id"] == order
    assert report["orders"][0]["type"] == "demo"
    assert report["quotas"]["listing"]["usage"][0]["title"] == "هدفون"
    assert report["quotas"]["studio"]["usage"] == []

    with TestClient(main.app) as other:
        credentials = {**CREDENTIALS, "username": "another-owner"}
        assert other.post("/api/auth/register", json=credentials).status_code == 204
        assert other.get(f"{path}/{account}").status_code == 403


def test_admin_can_view_another_accounts_avatar(monkeypatch):
    account = CLIENT.get("/api/auth/session").json()["accountId"]
    monkeypatch.setenv("STUDIO_ADMIN_ACCOUNT_ID", str(account))
    with TestClient(main.app) as other:
        credentials = {**CREDENTIALS, "username": "avatar-owner"}
        assert other.post("/api/auth/register", json=credentials).status_code == 204
        owner = other.get("/api/auth/session").json()["accountId"]
        path = f"/api/admin/accounts/{owner}/avatar"
        assert CLIENT.get(path).status_code == 204
        upload = other.put("/api/auth/avatar", files={"image": ("avatar.jpg", SAMPLE.read_bytes())})
        assert upload.status_code == 200
        assert other.get(path).status_code == 403
        assert TestClient(main.app).get(path).status_code == 401
        result = CLIENT.get(path)
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        assert result.content == upload.content
        assert CLIENT.get(f"/api/admin/accounts/{owner}").json()["hasAvatar"] is True
        assert CLIENT.get("/api/admin/accounts?q=avatar-owner").json()["accounts"][0]["hasAvatar"]


def test_admin_overview_counts_match_account_filters(monkeypatch):
    from time import time

    account = CLIENT.get("/api/auth/session").json()["accountId"]
    monkeypatch.setenv("STUDIO_ADMIN_ACCOUNT_ID", str(account))
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "1")
    now = time()
    with history_db(registry=True) as db:
        plans.tables(db)
        db.executemany(
            "INSERT INTO accounts VALUES (?, ?, ?, ?)",
            [(100, "soon-user", b"", b""), (101, "active-user", b"", b"")],
        )
        db.execute(
            "INSERT INTO demo_orders VALUES ('demo', 100, 99000, 30, 'paid', ?)",
            (now + 86400,),
        )
        db.execute("INSERT INTO subscriptions VALUES (101, ?)", (now + 8 * 86400,))
    for _ in range(plans.LIMIT):
        plans.finish(plans.reserve(account, "studio"), True)

    path = "/api/admin/accounts"
    for status, expected in {
        "free": ["studio-owner"],
        "active": ["active-user", "soon-user"],
        "expiring": ["soon-user"],
        "exhausted": ["studio-owner"],
    }.items():
        result = CLIENT.get(path, params={"status": status}).json()
        assert result["overview"] == {"all": 3, "active": 2, "expiring": 1, "exhausted": 1}
        assert [row["username"] for row in result["accounts"]] == expected
    assert (
        CLIENT.get(path, params={"status": "active", "q": "soon"}).json()["accounts"][0]["status"]
        == "expiring"
    )
    assert CLIENT.get(path, params={"status": "free", "q": "soon"}).json()["accounts"] == []
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "0")
    assert CLIENT.get(path, params={"status": "expiring"}).json()["accounts"] == []


def test_category_picker_validates_and_persists_hierarchy(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    picked = {
        **DETAILS,
        "category": "wrong label",
        "categoryGroup": "digital",
        "categoryType": "phone",
    }
    assert upload(details={**picked, "categoryGroup": "home"}).status_code == 422
    assert upload(details={**picked, "categoryType": "other", "category": "123"}).status_code == 422
    result = upload(details=picked)
    assert result.status_code == 200
    assert "گوشی موبایل" in result.json()["title"]

    item = {
        "id": "be559ac5-e5ac-4e26-aa1a-ec08a9541b47",
        "createdAt": 1770000000000,
        "title": result.json()["title"],
        "description": result.json()["description"],
        "featureText": "",
        "missing_information": result.json()["missing_information"],
        "details": picked,
    }
    assert CLIENT.post("/api/history", json=[item]).status_code == 204
    record = CLIENT.get("/api/history").json()[0]
    assert record["missing_information"] == result.json()["missing_information"]
    saved = record["details"]
    assert saved["categoryGroup"] == "digital"
    assert saved["categoryType"] == "phone"
    assert saved["category"] == "گوشی موبایل"
    assert (
        upload(details={**picked, "categoryType": "other", "category": "ضبط صدا"}).status_code
        == 200
    )


def test_archive_filters_before_pagination_and_keeps_legacy_search():
    from uuid import uuid4

    path = "/api/history"
    legacy = {
        "id": str(uuid4()),
        "createdAt": 1,
        "title": "کالای قبلی",
        "description": "",
        "featureText": "",
        "details": {"category": "كيف مدرسه"},
    }
    selected = {
        **legacy,
        "id": str(uuid4()),
        "createdAt": 2,
        "details": {"categoryGroup": "digital", "categoryType": "headphones", "brand": "Soundcore"},
    }
    other = [
        {**legacy, "id": str(uuid4()), "createdAt": index + 3, "details": None}
        for index in range(20)
    ]
    assert CLIENT.post(path, json=[legacy, selected] + other).status_code == 204
    first = CLIENT.get(path + "/archive").json()
    assert len(first["items"]) == 20
    assert first["nextOffset"] == 20
    assert (
        CLIENT.get(path + "/archive", params={"offset": 20}).json()["items"][0]["id"]
        == selected["id"]
    )
    matching = CLIENT.get(
        path + "/archive", params={"q": "soundCORE", "group": "digital", "kind": "headphones"}
    ).json()
    assert [item["id"] for item in matching["items"]] == [selected["id"]]
    assert matching["nextOffset"] is None
    assert (
        CLIENT.get(path + "/archive", params={"q": "کیف"}).json()["items"][0]["id"] == legacy["id"]
    )


def test_archive_thumbnail_uses_saved_photo():
    from uuid import uuid4

    item = {
        "id": str(uuid4()),
        "createdAt": 1,
        "title": "هدفون",
        "description": "",
        "featureText": "",
        "details": DETAILS,
    }
    path = f"/api/history/{item['id']}/thumbnail"
    assert CLIENT.get(path).status_code == 404
    assert (
        CLIENT.post(
            "/api/history/with-photos",
            data={"record": json.dumps(item)},
            files={"original": ("photo.jpg", SAMPLE.read_bytes())},
        ).status_code
        == 204
    )
    response = CLIENT.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"
    with Image.open(BytesIO(response.content)) as thumb:
        assert thumb.size == (96, 96)
    assert TestClient(main.app).get(path).status_code == 401


def test_studio_cutout_preserves_alpha_and_consumes_one_generation(monkeypatch):
    subject = Image.new("RGBA", (30, 20), (0, 0, 0, 0))
    subject.putpixel((15, 10), (200, 30, 40, 255))
    monkeypatch.setattr(images, "studio_subject", lambda _: subject.copy())
    response = upload(path="/api/studio?cutout=true")
    assert response.status_code == 200
    with Image.open(BytesIO(response.content)) as cutout:
        assert cutout.mode == "RGBA"
        assert cutout.getpixel((0, 0))[3] == 0
    session = CLIENT.get("/api/auth/session").json()
    assert session["quotas"]["studio"]["remaining"] == 2

    response = upload(path="/api/studio")
    assert response.status_code == 200
    with Image.open(BytesIO(response.content)) as photo:
        assert photo.mode == "RGB"
        assert photo.size == (800, 800)


def test_server_drafts_sync_conflict_and_account_isolation():
    from uuid import uuid4

    path = "/api/drafts"
    draft_path = f"{path}/{uuid4()}"
    record = {"details": {"brand": "Sony"}, "updatedAt": 1}
    request = {
        "data": {"record": json.dumps(record)},
        "files": {"original": ("photo.jpg", SAMPLE.read_bytes())},
    }
    assert CLIENT.put(draft_path, headers={"X-Draft-Account": "999"}, **request).status_code == 403
    created = CLIENT.put(draft_path, **request)
    assert created.status_code == 200
    version = created.json()["version"]
    photo_path = f"{draft_path}/photos/original"
    with TestClient(main.app, cookies=dict(CLIENT.cookies)) as device:
        (draft,) = device.get(path).json()
        assert draft["version"] == version
        assert draft["details"]["brand"] == "Sony"
        assert device.get(photo_path, params={"version": version}).content == SAMPLE.read_bytes()
        assert device.put(draft_path, **request).status_code == 409
        request["data"]["record"] = json.dumps({**record, "version": version})
        updated = device.put(draft_path, **request)
        assert updated.status_code == 200
        assert CLIENT.delete(draft_path, params={"version": version}).status_code == 409

    with TestClient(main.app) as stranger:
        assert stranger.get(path).status_code == 401
        assert (
            stranger.post(
                "/api/auth/register", json={**CREDENTIALS, "username": "draft-stranger"}
            ).status_code
            == 204
        )
        assert stranger.get(path).json() == []
        assert stranger.get(photo_path).status_code == 404

    assert (
        CLIENT.delete(draft_path, params={"version": updated.json()["version"]}).status_code == 204
    )
    assert CLIENT.get(path).json() == []
    assert CLIENT.get(photo_path).status_code == 404
    assert CLIENT.put(draft_path, **request).status_code == 409


def test_draft_replay_after_lost_response_preserves_version_and_data():
    from uuid import uuid4

    draft_path = f"/api/drafts/{uuid4()}"
    token = str(uuid4())
    record = {"details": {"brand": "Sony"}, "updatedAt": 1, "writeVersion": token}

    def put(payload, image=None):
        if image is None:
            image = SAMPLE.read_bytes()
        return CLIENT.put(
            draft_path,
            data={"record": json.dumps(payload)},
            files={"original": ("photo.jpg", image)},
        )

    assert put(record).json()["version"] == token
    assert put(record).json()["version"] == token
    assert put(record, b"invalid").status_code == 422
    changed = {**record, "details": {"brand": "Changed"}}
    assert put(changed).json()["version"] == token
    (item,) = CLIENT.get("/api/drafts").json()
    assert item["details"]["brand"] == "Sony"
    assert "writeVersion" not in item
    next_token = str(uuid4())
    newer = {**changed, "version": token, "writeVersion": next_token}
    assert put(newer).json()["version"] == next_token
    assert put(record).status_code == 409
    assert CLIENT.delete(draft_path, params={"version": token}).status_code == 409
    assert CLIENT.delete(draft_path, params={"version": next_token}).status_code == 204
    assert put(newer).status_code == 409


def test_recent_admin_orders_are_private_and_filtered(monkeypatch):
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "1")
    account = CLIENT.get("/api/auth/session").json()["accountId"]
    path = "/api/admin/orders"
    assert TestClient(main.app).get(path).status_code == 401
    monkeypatch.delenv("STUDIO_ADMIN_ACCOUNT_ID", raising=False)
    assert CLIENT.get(path).status_code == 403
    monkeypatch.setenv("STUDIO_ADMIN_ACCOUNT_ID", str(account))

    paid = CLIENT.post("/api/demo-orders").json()["id"]
    assert CLIENT.post(f"/api/demo-orders/{paid}/pay").status_code == 200
    with TestClient(main.app) as other:
        credentials = {**CREDENTIALS, "username": "recent-buyer"}
        assert other.post("/api/auth/register", json=credentials).status_code == 204
        pending = other.post("/api/demo-orders").json()["id"]
        assert other.get(path).status_code == 403
    response = CLIENT.get(path)
    assert response.headers["cache-control"] == "no-store"
    orders = response.json()["orders"]
    assert [item["id"] for item in orders] == [pending, paid]
    assert orders[0]["username"] == "recent-buyer"
    assert orders[0]["type"] == "demo"
    assert orders[1]["accountId"] == account
    assert CLIENT.get(path, params={"status": "paid"}).json()["orders"] == [orders[1]]


def test_studio_busy_request_does_not_consume_quota(monkeypatch):
    started = Event()
    release = Event()

    def slow_studio(_):
        started.set()
        assert release.wait(timeout=10)
        return b"png"

    monkeypatch.setattr(main, "studio_png", slow_studio)

    assert remaining_quotas(CLIENT) == {
        "listing": 3,
        "studio": 3,
    }

    with ThreadPoolExecutor(max_workers=2) as pool:
        running = pool.submit(generate_for, CLIENT, "studio")

        try:
            assert started.wait(timeout=10)

            busy = generate_for(CLIENT, "studio")

            assert busy.status_code == 503
            assert busy.headers["Retry-After"] == "3"
            assert main.OTHER_QUOTA_REMAINING not in busy.headers

            assert remaining_quotas(CLIENT) == {
                "listing": 3,
                "studio": 2,
            }
        finally:
            release.set()

        assert running.result(timeout=10).status_code == 200

    assert remaining_quotas(CLIENT) == {
        "listing": 3,
        "studio": 2,
    }

    monkeypatch.setattr(main, "studio_png", lambda _: b"png")

    assert generate_for(CLIENT, "studio").status_code == 200

    assert remaining_quotas(CLIENT) == {
        "listing": 3,
        "studio": 1,
    }


def test_image_endpoints_do_not_depend_on_prevalidation(monkeypatch):
    """The browser can skip /validate; every upload endpoint remains authoritative."""
    from uuid import uuid4

    monkeypatch.setenv("AI_PROVIDER", "demo")
    item = {
        "id": str(uuid4()),
        "createdAt": 1,
        "title": "عنوان",
        "description": "متن",
        "featureText": "",
        "details": DETAILS,
    }
    draft = {"details": DETAILS, "updatedAt": 1}
    valid = SAMPLE.read_bytes()
    invalid = b"not an image"
    for content in (invalid, images.encode(Image.new("RGB", (4, 4)), "BMP")):
        assert upload(content).status_code == 422
        assert upload(content, "/api/studio?cutout=true").status_code == 422
        assert (
            CLIENT.post(
                "/api/history/with-photos",
                data={"record": json.dumps(item)},
                files={"original": ("fake.jpg", content)},
            ).status_code
            == 422
        )
        assert (
            CLIENT.post(
                "/api/history/with-photos",
                data={"record": json.dumps(item)},
                files={"original": ("valid.jpg", valid), "studio": ("fake.png", content)},
            ).status_code
            == 422
        )
        for field in ("original", "studio", "cutout"):
            assert (
                CLIENT.put(
                    f"/api/drafts/{uuid4()}",
                    data={"record": json.dumps(draft)},
                    files={field: ("fake.png", content)},
                ).status_code
                == 422
            )
        assert (
            CLIENT.put("/api/auth/avatar", files={"image": ("fake.jpg", content)}).status_code
            == 422
        )

    # Pixel limit must still be enforced even with a valid image format.
    monkeypatch.setattr(images, "MAX_PIXELS", 1)
    assert upload(valid).status_code == 422
    assert upload(valid, "/api/studio?cutout=true").status_code == 422
    assert CLIENT.get("/api/history").json() == []
    assert CLIENT.get("/api/drafts").json() == []
    quotas = CLIENT.get("/api/auth/session").json()["quotas"]
    assert quotas["listing"]["remaining"] == quotas["studio"]["remaining"] == 3


def test_public_subscription_information_does_not_enable_demo_payment(monkeypatch):
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "1")
    order = CLIENT.post("/api/demo-orders").json()["id"]
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "0")
    session = CLIENT.get("/api/auth/session").json()
    assert session["demoCheckout"] is False
    assert session["amount"] == 99000
    assert session["paid"] is False
    assert CLIENT.post("/api/demo-orders").status_code == 404
    assert CLIENT.get(f"/api/demo-orders/{order}").status_code == 404
    assert CLIENT.post(f"/api/demo-orders/{order}/pay").status_code == 404
    assert CLIENT.get("/api/auth/session").json()["paid"] is False


def test_admin_only_demo_checkout(monkeypatch):
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "admin")
    account = CLIENT.get("/api/auth/session").json()["accountId"]
    monkeypatch.setenv("STUDIO_ADMIN_ACCOUNT_ID", str(account))
    assert CLIENT.get("/api/auth/session").json()["demoCheckout"] is True

    def order():
        return "/api/demo-orders/" + CLIENT.post("/api/demo-orders").json()["id"]

    for decision, status in (("fail", "failed"), ("cancel", "cancelled")):
        path = order()
        assert CLIENT.post(path + "/" + decision).json()["status"] == status
        assert CLIENT.post(path + "/pay").json()["status"] == status
        assert not CLIENT.get("/api/auth/session").json()["paid"]
    path = order()
    receipt = CLIENT.post(path + "/pay").json()
    assert receipt["amount"] == 99000 and receipt["days"] == 30
    assert CLIENT.post(path + "/pay").json() == receipt
    assert CLIENT.get("/api/auth/session").json()["paid"]
    with TestClient(main.app) as other:
        assert (
            other.post(
                "/api/auth/register",
                json={"username": "other-buyer", "password": "other-password-123"},
            ).status_code
            == 204
        )
        session = other.get("/api/auth/session").json()
        assert not session["demoCheckout"] and not session["paid"]
        assert other.post("/api/demo-orders").status_code == 404
        assert other.get(path).status_code == 404
        assert other.post(path + "/pay").status_code == 404
    monkeypatch.setenv("STUDIO_DEMO_CHECKOUT", "0")
    assert not CLIENT.get("/api/auth/session").json()["paid"]
    assert CLIENT.post(path + "/pay").status_code == 404
