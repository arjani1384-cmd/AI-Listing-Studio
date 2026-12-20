"""Validate uploads and produce studio images in memory."""

import os
from functools import lru_cache
from io import BytesIO
from threading import Lock

from PIL import Image, ImageOps

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 25_000_000
FORMATS = {"JPEG", "PNG", "WEBP"}
_session_lock = Lock()


class ImageInputError(ValueError):
    pass


def decode(data: bytes) -> Image.Image:
    if not data:
        raise ImageInputError("فایل تصویر خالی است.")
    if len(data) > MAX_BYTES:
        raise ImageInputError("حجم تصویر باید حداکثر ۱۰ مگابایت باشد.")
    try:
        with Image.open(BytesIO(data)) as source:
            if source.format not in FORMATS:
                raise ImageInputError("فرمت تصویر باید JPEG، PNG یا WebP باشد.")
            if source.width * source.height > MAX_PIXELS:
                raise ImageInputError("ابعاد تصویر بیش از حد مجاز است.")
            image = ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ImageInputError("فایل تصویر سالم یا قابل خواندن نیست.") from exc
    image.info.clear()
    return image


def encode(image: Image.Image, format: str = "PNG", **options) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format=format, **options)
    return buffer.getvalue()


def vision_jpeg(image: Image.Image) -> bytes:
    image = image.copy()
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", image.size, "white")
    canvas.paste(image, mask=image.getchannel("A"))
    return encode(canvas, "JPEG", quality=86, optimize=True)


@lru_cache(maxsize=1)
def segmentation_session():
    import onnxruntime as ort
    from rembg import new_session

    threads = int(os.getenv("STUDIO_ONNX_THREADS", "2"))
    if not 1 <= threads <= 16:
        raise ValueError("STUDIO_ONNX_THREADS must be between 1 and 16")

    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False

    return new_session(
        "u2net",
        sess_opts=options,
        providers=["CPUExecutionProvider"],
    )


def studio_subject(image: Image.Image) -> Image.Image:
    from rembg import remove

    image = image.copy()
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    with _session_lock:
        session = segmentation_session()
        subject = remove(image, session=session).convert("RGBA")
    bounds = subject.getchannel("A").getbbox()
    if bounds is None:
        raise ImageInputError("سوژه در تصویر پیدا نشد. عکس واضح‌تری انتخاب کن.")
    return subject.crop(bounds)


def studio_cutout_png(image: Image.Image) -> bytes:
    subject = studio_subject(image)
    subject.thumbnail((800, 800), Image.Resampling.LANCZOS)
    return encode(subject)


def studio_png(image: Image.Image) -> bytes:
    subject = studio_subject(image)
    subject.thumbnail((640, 640), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (800, 800), "#f5f4ef")
    canvas.alpha_composite(subject, ((800 - subject.width) // 2, (800 - subject.height) // 2))
    return encode(canvas.convert("RGB"))
