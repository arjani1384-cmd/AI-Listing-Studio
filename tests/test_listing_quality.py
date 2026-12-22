from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.history import HistoryItem
from backend.listings import Seller, normalize


def headphones(**kwargs):
    return Seller(categoryGroup="digital", categoryType="headphones", condition="used", **kwargs)


def test_closed_case_does_not_imply_contents_or_functionality():
    result = normalize(
        {
            "visual_features": ["navy", "closed_earbud_case", "earbud_case", "rounded_corners"],
            "title": "هدفون بلوتوثی اصل",
            "brand": "Soundcore",
            "price": 1000000,
        },
        headphones(),
    )
    assert result["title"] == "هدفون و هندزفری دست‌دوم"
    assert "نمای بیرونی کیس بسته" in result["description"]
    assert result["features"] == ["رنگ سرمه‌ای", "کیس بستهٔ هندزفری در تصویر", "گوشه‌های گرد"]
    assert "آیا خود هندزفری‌ها همراه کیس هستند؟" in result["missing_information"]
    assert "Soundcore" not in str(result)
    assert "بلوتوث" not in str(result)
    assert "price" not in result


def test_generic_case_detection_also_needs_confirmation():
    payload = {"visual_features": ["black", "earbud_case"]}
    result = normalize(payload, headphones())
    assert "کیس هندزفری دیده می‌شود" in result["description"]
    assert "بسته" not in result["description"]
    assert "آیا خود هندزفری‌ها همراه کیس هستند؟" in result["missing_information"]
    assert result["features"] == ["رنگ مشکی", "کیس هندزفری در تصویر"]
    # Do not ask again when the seller already supplied accessory details.
    supplied = normalize(payload, headphones(notes="فقط کیس، بدون هندزفری."))
    assert supplied["missing_information"] == []
    assert supplied["description"].endswith("فقط کیس، بدون هندزفری.")


def test_conflicting_colors_and_unrelated_features_are_not_used():
    result = normalize(
        {
            "visual_features": [
                "blue",
                "black",
                "blue",
                "shoelaces",
                "visible_screen",
                "carry_handle",
            ]
        },
        headphones(),
    )
    assert result["features"] == ["دستهٔ حمل"]
    assert "رنگ" not in result["description"]


def test_missing_fields_do_not_block_listing_or_repeat_in_notes():
    empty = normalize({}, headphones())
    assert empty["title"]
    assert len(empty["missing_information"]) == 2
    complete = normalize({}, headphones(brand="Sony", model="XM5", notes="سالم و بدون ایراد."))
    assert complete["missing_information"] == []
    assert complete["description"].endswith("سالم و بدون ایراد.")
    assert complete["title"] == "هدفون و هندزفری Sony XM5 دست‌دوم"


def test_unknown_condition_is_not_asserted():
    result = normalize({}, Seller(category="کتاب", condition="unknown"))
    assert result["title"] == "کتاب"
    assert "نامشخص" not in result["description"]
    assert any("وضعیت" in item for item in result["missing_information"])


def test_mismatched_photo_contributes_no_visual_claims():
    result = normalize({"photo_mismatch": True, "visual_features": ["black"]}, headphones())
    assert result["photo_mismatch"] is True
    assert result["features"] == []
    assert "مشکی" not in result["description"]


@pytest.mark.parametrize("invalid", ["false", 0, 1, None])
def test_mismatch_must_be_boolean(invalid):
    with pytest.raises(ValidationError):
        normalize({"photo_mismatch": invalid}, headphones())


def test_maximum_seller_identity_fits_history_contract():
    result = normalize(
        {},
        Seller(category="ک" * 100, brand="ب" * 80, model="م" * 80, condition="for_parts"),
    )
    assert len(result["title"]) <= 270
    assert "م" * 80 in result["title"]
    assert "قطعات" in result["description"]


def test_missing_information_round_trips_and_legacy_history_still_loads():
    item = {
        "id": str(uuid4()),
        "createdAt": 1,
        "title": "هدفون",
        "description": "توضیحات",
        "featureText": "",
    }
    assert HistoryItem.model_validate(item).missing_information == []
    questions = normalize({}, headphones())["missing_information"]
    saved = HistoryItem.model_validate({**item, "missing_information": questions})
    assert HistoryItem.model_validate_json(saved.model_dump_json()).missing_information == questions
