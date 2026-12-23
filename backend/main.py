"""FastAPI entry point and production frontend serving."""

import logging
import os
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Annotated

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from . import admin, checkout, drafts, plans, transfers
from .auth import configured_public_origin, require_session
from .auth import router as auth_router
from .history import router as history_router
from .images import MAX_BYTES, ImageInputError, decode, studio_cutout_png, studio_png, vision_jpeg
from .listings import DEFAULT_MODEL, Seller, demo_listing, groq_listing, ollama_listing

logger = logging.getLogger(__name__)
_studio_gate = Lock()
ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
configured_public_origin()  # Fail early if the external-origin configuration is invalid.
app = FastAPI(title="AI Listing Studio")
app.include_router(auth_router)
app.include_router(admin.router)
app.include_router(checkout.router)
protected = [Depends(require_session)]
OTHER_QUOTA_REMAINING = "X-Other-Quota-Remaining"
app.include_router(history_router, dependencies=protected)
app.include_router(drafts.router, dependencies=protected)
app.include_router(transfers.router, dependencies=protected)


@app.get("/healthz", include_in_schema=False)
def health():
    return {"status": "ok"}


def provider_settings() -> tuple[str, str, str]:
    return (
        os.getenv("AI_PROVIDER", "groq").strip().lower(),
        os.getenv("GROQ_API_KEY", "").strip(),
        os.getenv("GROQ_MODEL", "").strip() or DEFAULT_MODEL,
    )


async def image_bytes(image: UploadFile) -> bytes:
    try:
        data = await image.read(MAX_BYTES + 1)
    finally:
        await image.close()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "حجم تصویر باید حداکثر ۱۰ مگابایت باشد.")
    return data


@app.get("/api/status", dependencies=protected)
def status():
    mode, key, _ = provider_settings()
    return {"mode": mode, "ready": mode in {"demo", "ollama"} or (mode == "groq" and bool(key))}


def decode_upload(data: bytes):
    try:
        return decode(data)
    except ImageInputError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/api/images/validate", status_code=204, dependencies=protected)
async def validate_image(image: Annotated[UploadFile, File()]):
    await run_in_threadpool(decode_upload, await image_bytes(image))
    return Response(status_code=204)


@app.post("/api/studio", dependencies=protected)
async def studio(
    request: Request,
    image: Annotated[UploadFile | None, File()] = None,
    cutout: bool = False,
    image_ref: Annotated[str | None, Form()] = None,
):
    image = await run_in_threadpool(
        transfers.resolve_upload, request.state.account, image, image_ref, required=True
    )
    data = await image_bytes(image)

    def generate():
        reservation = plans.reserve(request.state.account, "studio")
        result = None
        acquired = False
        started = perf_counter()
        try:
            acquired = _studio_gate.acquire(blocking=False)
            if not acquired:
                raise HTTPException(
                    503,
                    "سرور مشغول است. دوباره تلاش کن.",
                    headers={"Retry-After": "3"},
                )

            try:
                result = (studio_cutout_png if cutout else studio_png)(decode(data))
            except ImageInputError as exc:
                raise HTTPException(422, str(exc)) from None
            except Exception:
                logger.exception("Studio image processing failed")
                raise HTTPException(
                    503,
                    "پردازش تصویر انجام نشد. در اجرای اول اتصال دانلود مدل را بررسی کن و دوباره تلاش کن.",
                ) from None
        finally:
            try:
                other_remaining = plans.finish(reservation, result is not None)
            finally:
                if acquired:
                    _studio_gate.release()
                    logger.info(
                        "Studio processing duration: %.3fs",
                        perf_counter() - started,
                    )
        return result, other_remaining

    result, other_remaining = await run_in_threadpool(generate)
    headers = {"Cache-Control": "no-store"}
    if other_remaining is not None:
        headers[OTHER_QUOTA_REMAINING] = str(other_remaining)
    return Response(result, media_type="image/png", headers=headers)


@app.post("/api/listings", dependencies=protected)
async def listing(
    request: Request,
    response: Response,
    details: Annotated[str, Form()],
    image: Annotated[UploadFile | None, File()] = None,
    image_ref: Annotated[str | None, Form()] = None,
):
    image = await run_in_threadpool(
        transfers.resolve_upload, request.state.account, image, image_ref, required=True
    )
    data = await image_bytes(image)
    try:
        seller = Seller.model_validate_json(details)
    except ValidationError:
        raise HTTPException(
            422, "اطلاعات کالا را بررسی کن. بعضی فیلدها نامعتبر یا بیش از اندازه طولانی‌اند."
        ) from None

    if not any(char.isalpha() for char in seller.category):
        raise HTTPException(422, "نام دسته‌بندی کالا را وارد کن.")
    if "condition" not in seller.model_fields_set:
        raise HTTPException(422, "دسته‌بندی و وضعیت کالا را وارد کن.")

    def generate():
        original = decode_upload(data)
        mode, key, model = provider_settings()
        if mode == "demo":
            return demo_listing(seller)
        if mode == "ollama":
            try:
                return ollama_listing(vision_jpeg(original), seller, "qwen2.5vl:3b")
            except httpx.TimeoutException:
                raise HTTPException(504, "تحلیل مدل محلی بیش از حد طول کشید.") from None
            except httpx.HTTPStatusError as exc:
                message = (
                    "مدل محلی پیدا نشد. مدل تنظیم‌شده را در Ollama دانلود کن."
                    if exc.response.status_code == 404
                    else "Ollama نتوانست عکس را تحلیل کند."
                )
                raise HTTPException(502, message) from None
            except httpx.HTTPError:
                raise HTTPException(503, "به Ollama وصل نشدیم. برنامهٔ Ollama را باز کن.") from None
            except (ValueError, KeyError, TypeError, AttributeError):
                raise HTTPException(502, "پاسخ مدل محلی معتبر نبود.") from None
        if mode != "groq" or not key:
            raise HTTPException(503, "برای تولید آگهی، تنظیمات Groq را در فایل .env تکمیل کن.")
        try:
            return groq_listing(vision_jpeg(original), seller, key, model)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            messages = {
                400: "Groq درخواست را نپذیرفت. سازگاری مدل تنظیم‌شده با تصویر و JSON را بررسی کن.",
                401: "کلید Groq معتبر نیست. تنظیمات .env را بررسی کن.",
                403: "حساب Groq به این درخواست یا مدل دسترسی ندارد.",
                404: "مدل Groq پیدا نشد. مقدار GROQ_MODEL را بررسی کن.",
                429: "سقف درخواست‌های Groq پر شده است. کمی صبر کن و دوباره تلاش کن.",
            }
            raise HTTPException(
                503 if code == 429 else 502, messages.get(code, "Groq موقتاً پاسخ نمی‌دهد.")
            ) from None
        except httpx.TimeoutException:
            raise HTTPException(504, "زمان دریافت پاسخ Groq تمام شد. دوباره تلاش کن.") from None
        except (httpx.HTTPError, ImportError):
            raise HTTPException(
                502, "اتصال به Groq برقرار نشد. اتصال شبکه و پراکسی را بررسی کن."
            ) from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise HTTPException(
                502, "پاسخ Groq برای ساخت آگهی معتبر نبود. دوباره تلاش کن."
            ) from None

    def metered_generation():
        reservation = plans.reserve(request.state.account, "listing")
        result = None
        try:
            result = generate()
        finally:
            other_remaining = plans.finish(
                reservation, result is not None, result.get("title") if result else None
            )
        return result, other_remaining

    result, other_remaining = await run_in_threadpool(metered_generation)
    if other_remaining is not None:
        response.headers[OTHER_QUOTA_REMAINING] = str(other_remaining)
    return result


DIST = ROOT / "web" / "dist"
if DIST.is_dir():
    if (DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(DIST / "index.html")

    @app.get("/Vazirmatn-Regular.ttf", include_in_schema=False)
    def font():
        return FileResponse(DIST / "Vazirmatn-Regular.ttf")

    @app.get("/sample-headphones.jpg", include_in_schema=False)
    def sample():
        return FileResponse(DIST / "sample-headphones.jpg")
