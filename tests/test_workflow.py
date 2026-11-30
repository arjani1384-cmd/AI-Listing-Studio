import json
import os
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import auth, images, listings, main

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

    assert result["title"] == "کیف لپ‌تاپ CAT C33835XL"
    assert result["description"] == (
        "کیف لپ‌تاپ CAT C33835XL برای فروش عرضه می‌شود.\nوضعیت: دست‌دوم.\nبند اصلی همراه کیف است."
    )
    assert result["features"] == ["رنگ مشکی", "جیب زیپ‌دار"]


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
        assert saved["details"] == item["details"]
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
    assert "رنگ آبی" in result["features"]
    assert result["photo_mismatch"] is True


def test_login_protects_history_and_logout_revokes_session():
    with TestClient(main.app) as visitor:
        assert visitor.get("/api/history").status_code == 401
        assert visitor.post("/api/auth/register", json=CREDENTIALS).status_code == 409
        assert visitor.post("/api/listings").status_code == 401
        assert (
            visitor.post(
                "/api/auth/login", json={**CREDENTIALS, "password": "wrong-password"}
            ).status_code
            == 401
        )
        login = visitor.post("/api/auth/login", json=CREDENTIALS)
        assert login.status_code == 204
        assert "httponly" in login.headers["set-cookie"].lower()
        assert visitor.get("/api/auth/session").json()["authenticated"] is True
        assert visitor.get("/api/status").status_code == 200
        assert visitor.post("/api/auth/logout").status_code == 204
        assert visitor.get("/api/auth/session").json()["accountId"] < 0
        assert visitor.get("/api/history").json() == []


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


def test_guest_allowance_survives_registration_until_subscription(monkeypatch):
    from backend import plans
    from backend.history import history_db

    monkeypatch.setenv("AI_PROVIDER", "demo")
    with TestClient(main.app) as guest:
        assert guest.get("/api/auth/session").json()["remaining"] == 3

        def generate(photo):
            return guest.post(
                "/api/listings",
                files={"image": ("product.jpg", photo)},
                data={"details": json.dumps(DETAILS)},
            )

        def studio():
            return guest.post("/api/studio", files={"image": ("product.jpg", SAMPLE.read_bytes())})

        monkeypatch.setattr(main, "studio_png", lambda _: b"png")
        assert studio().status_code == 200
        assert generate(b"invalid").status_code == 422
        for _ in range(3):
            assert generate(SAMPLE.read_bytes()).status_code == 200
        assert studio().status_code == 403
        assert generate(SAMPLE.read_bytes()).status_code == 403
        assert (
            guest.post("/api/auth/register", json={**CREDENTIALS, "username": "buyer"}).status_code
            == 204
        )
        state = guest.get("/api/auth/session").json()
        assert state["remaining"] == 0
        assert studio().status_code == 403
        assert generate(SAMPLE.read_bytes()).status_code == 403
        with history_db(registry=True) as db:
            db.execute(
                "INSERT INTO subscriptions VALUES (?,?)",
                (state["accountId"], plans.time.time() + 86400),
            )
        assert generate(SAMPLE.read_bytes()).status_code == 200
        assert studio().status_code == 200


def test_existing_guest_history_can_move_to_account_without_new_generation():
    with TestClient(main.app) as browser:
        browser.get("/api/auth/session")
        item = {
            "id": "cb0ea4b8-2025-4476-b9cc-ccc17baab134",
            "createdAt": 1,
            "title": "guest",
            "description": "saved listing",
            "featureText": "",
        }
        assert browser.post("/api/history", json=[item]).status_code == 204
        assert browser.post("/api/auth/login", json=CREDENTIALS).status_code == 204
        assert browser.get("/api/auth/session").json()["guestHistoryCount"] == 1
        assert browser.post("/api/auth/import-guest-history").json()["moved"] == 1
        assert browser.post("/api/auth/import-guest-history").json()["moved"] == 0
        assert browser.get("/api/history").json()[0]["id"] == item["id"]
        assert browser.get("/api/auth/session").json()["remaining"] == 3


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
