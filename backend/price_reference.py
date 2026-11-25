"""Historical asking prices for the supported demonstration model."""

import json
from pathlib import Path
from statistics import median

from .listings import Seller

SAMPLES = json.loads(Path(__file__).with_name("iphone13_samples.json").read_text(encoding="utf-8"))
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
MODELS = {
    "iphone13128",
    "iphone13128gb",
    "آیفون۱۳۱۲۸".translate(DIGITS),
    "آیفون13128گیگ",
    "آیفون13128گیگابایت",
}
NOTICE = (
    "دمو با قیمت‌های تاریخی یک فروشگاه. هر سه کالا ناموجودند و قیمت روز از این نمونه‌ها مشخص نیست."
)


def historical_price_reference(seller: Seller) -> dict | None:
    model = "".join(ch for ch in seller.model.lower().translate(DIGITS) if ch.isalnum())
    if seller.condition != "used" or seller.brand.lower() not in {"apple", "اپل"}:
        return None
    if model not in MODELS:
        return None
    prices = [sample["price"] for sample in SAMPLES]
    return {
        "median": int(median(prices)),
        "min": min(prices),
        "max": max(prices),
        "checked_on": "۲۰۲۶-۱۱-۲۵",
        "notice": NOTICE,
        "samples": SAMPLES,
    }
