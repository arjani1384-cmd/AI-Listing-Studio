import json
import os
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend import images, listings, main

CLIENT = TestClient(main.app)
DETAILS = {"category": "هدفون", "model": "مدل الف", "condition": "used"}
LISTING = {"title": "هدفون دست‌دوم", "description": "یک هدفون دست‌دوم برای فروش عرضه می‌شود."}
PRICE = {"min_toman": 1000, "max_toman": 2000, "confidence": "low", "basis": "وضعیت کالا"}
SAMPLE = Path(__file__).resolve().parents[1] / "web" / "public" / "sample-headphones.jpg"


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
    assert response.json()["price_status"] == "unavailable"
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


def test_groq_packet_and_valid_price(monkeypatch):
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
    assert response.json()["price"]["max_toman"] == 2000
    assert response.json()["price_status"] == "available"


@pytest.mark.parametrize("invalid", ["1000", 1000.0, True, 2001])
def test_invalid_price_retains_listing(monkeypatch, invalid):
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")

    def fake(jpeg, seller, key, model):
        return listings.normalize(
            {**LISTING, "price": {**PRICE, "min_toman": invalid}},
            seller,
        )

    monkeypatch.setattr(main, "groq_listing", fake)
    response = upload()
    assert response.status_code == 200
    assert response.json()["title"] == "هدفون مدل الف"
    assert response.json()["price"] is None
    assert response.json()["price_status"] == "invalid"


def test_incomplete_seller_context_discards_price():
    result = listings.normalize(
        {**LISTING, "price": PRICE}, listings.Seller(category="هدفون", condition="used")
    )
    assert result["price_status"] == "missing_details"
    assert result["price"] is None
    assert "برند یا مدل کالا چیست؟" in result["questions"]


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
    assert result["questions"] == []
    assert result["price_status"] == "unavailable"
    assert result["price"] is None


def test_historical_demo_price_is_calculated_and_model_specific(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    details = {**DETAILS, "brand": "Apple", "model": "iPhone 13 128GB"}
    result = upload(details=details).json()
    reference = result["historical_price_reference"]
    assert (reference["min"], reference["median"], reference["max"]) == (
        49_000_000,
        75_000_000,
        78_000_000,
    )
    assert "ناموجود" in reference["notice"]
    assert len({sample["url"] for sample in reference["samples"]}) == 3
    assert result["price"] is None
    for change in ({"model": "iPhone 13 256GB"}, {"condition": "new"}):
        assert upload(details={**details, **change}).json()["historical_price_reference"] is None


def test_sqlite_history_migration_edit_and_delete(monkeypatch, tmp_path):
    monkeypatch.setenv("LISTING_HISTORY_DB", str(tmp_path / "history.sqlite3"))
    item = {
        "id": "be559ac5-e5ac-4e26-aa1a-ec08a9541b47",
        "createdAt": 1770000000000,
        "title": "آگهی قبلی",
        "description": "متن",
        "featureText": "",
        "questions": [],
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
        "questions": [],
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

    with TestClient(main.app) as fresh:
        (saved,) = fresh.get(url).json()
        assert saved["details"] == item["details"]
        assert saved["hasImage"] and saved["hasStudio"]
        for kind, content, media in (
            ("original", original, "image/jpeg"),
            ("studio", studio, "image/png"),
        ):
            response = fresh.get(f"{record}/photos/{kind}")
            assert response.content == content
            assert response.headers["content-type"] == media
        for invalid in (0, -1, "2000000"):
            edit = {"field": "reference_price_toman", "value": invalid}
            assert fresh.patch(record, json=edit).status_code == 422
        edit = {"field": "reference_price_toman", "value": 2_000_000}
        assert fresh.patch(record, json=edit).status_code == 204
        assert fresh.get(url).json()[0]["reference_price_toman"] == 2_000_000
        assert fresh.patch(record, json={**edit, "value": None}).status_code == 204
        assert fresh.get(url).json()[0]["reference_price_toman"] is None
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

    def mock_chat(self, url, *, json):
        assert url == "http://127.0.0.1:11434/api/chat"
        assert json["model"] == "qwen2.5vl:3b"
        assert json["messages"][1]["images"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": '{"visual_features":["blue"],"photo_mismatch":true}'}},
        )

    monkeypatch.setattr(httpx.Client, "post", mock_chat)
    result = upload().json()
    assert "رنگ آبی" in result["features"]
    assert result["photo_mismatch"] is True
    assert result["price"] is None


@pytest.mark.parametrize(
    ("estimate", "mismatch", "expected_status"),
    [
        ({"min_toman": 800_000, "max_toman": 1_100_000}, False, "available"),
        ({"min_toman": 1_100_000, "max_toman": 800_000}, False, "invalid"),
        ({"min_toman": 800_000, "max_toman": 1_100_000}, True, "unavailable"),
    ],
)
def test_local_price_range(monkeypatch, estimate, mismatch, expected_status):
    monkeypatch.setenv("AI_PROVIDER", "ollama")

    def mock_chat(self, url, *, json):
        assert "model" in json["messages"][1]["content"]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": dumps_estimate}},
        )

    dumps_estimate = json.dumps({"price": estimate, "photo_mismatch": mismatch})
    monkeypatch.setattr(httpx.Client, "post", mock_chat)
    result = upload().json()
    assert result["price_status"] == expected_status
    if expected_status == "available":
        assert result["price"]["confidence"] == "low"
        assert result["price"]["min_toman"] == estimate["min_toman"]
        assert result["price"]["max_toman"] == estimate["max_toman"]
    else:
        assert result["price"] is None
