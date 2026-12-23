"""Small, resumable, account-scoped uploads; existing photo endpoints stay compatible."""

import hashlib
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response, UploadFile
from starlette.concurrency import run_in_threadpool

from .images import MAX_BYTES, ImageInputError, decode

router = APIRouter(prefix="/api/image-transfer")
MAX_CHUNK = 32 * 1024
ACCOUNT_LIMIT = 40 * 1024 * 1024
GLOBAL_LIMIT = 256 * 1024 * 1024
TTL = 6 * 3600
DIGEST = re.compile(r"[0-9a-f]{64}")
ROOT = Path(__file__).resolve().parents[1]
# This exact public sample may be reused without uploading its bytes.
SAMPLE_DIGEST = "f016890191b6521b756cc995e3b608b0bdcff3c242eb12cf467cbc1f7c228f73"


def sample_bytes(ref):
    if ref != SAMPLE_DIGEST:
        return None
    for folder in ("dist", "public"):
        path = ROOT / "web" / folder / "sample-headphones.jpg"
        if path.is_file():
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() == ref:
                return data
    return None


def check_ref(ref):
    if not DIGEST.fullmatch(ref):
        raise HTTPException(422, "شناسهٔ تصویر معتبر نیست.")


@contextmanager
def cache_db():
    # Separate cache, not the user history DB. Old versions can ignore it.
    from .history import history_path

    path = history_path(0).with_name("image-transfer-cache.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS transfers (
            account INTEGER, digest TEXT, total INTEGER, data BLOB,
            ready INTEGER, touched REAL, PRIMARY KEY(account, digest)
        )""")
        yield db


def progress(db, account, ref):
    return db.execute(
        "SELECT total, length(data), ready FROM transfers WHERE account=? AND digest=?",
        (account, ref),
    ).fetchone()


@router.get("/{ref}")
def status(ref: str, request: Request, response: Response):
    check_ref(ref)
    response.headers["Cache-Control"] = "no-store"
    sample = sample_bytes(ref)
    if sample is not None:
        return {"offset": len(sample), "ready": True}
    with cache_db() as db:
        db.execute("DELETE FROM transfers WHERE touched<?", (time.time() - TTL,))
        row = progress(db, request.state.account, ref)
        if row:
            db.execute(
                "UPDATE transfers SET touched=? WHERE account=? AND digest=?",
                (time.time(), request.state.account, ref),
            )
    return {"offset": row[1] if row else 0, "ready": bool(row and row[2])}


def append_chunk(account, ref, offset, total, chunk):
    now = time.time()
    with cache_db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM transfers WHERE touched<?", (now - TTL,))
        row = progress(db, account, ref)
        if row is None:
            if offset:
                return {"offset": 0, "ready": False}
            count, allocated = db.execute(
                "SELECT count(*), coalesce(sum(total),0) FROM transfers WHERE account=?",
                (account,),
            ).fetchone()
            global_count, global_size = db.execute(
                "SELECT count(*), coalesce(sum(total),0) FROM transfers"
            ).fetchone()
            if (
                count >= 32 or allocated + total > ACCOUNT_LIMIT
                or global_count >= 512 or global_size + total > GLOBAL_LIMIT
            ):
                raise HTTPException(507, "فضای موقت انتقال پر است. بعداً تلاش کن.")
            db.execute(
                "INSERT INTO transfers VALUES (?, ?, ?, ?, 0, ?)",
                (account, ref, total, b"", now),
            )
            row = (total, 0, 0)
        if total != row[0]:
            raise HTTPException(409, "حجم تصویر با انتقال قبلی یکسان نیست.")
        if row[2]:
            return {"offset": row[1], "ready": True}
        if offset != row[1]:
            return {"offset": row[1], "ready": False}
        end = offset + len(chunk)
        db.execute(
            """UPDATE transfers SET data=CAST(data || ? AS BLOB), touched=?
               WHERE account=? AND digest=?""",
            (chunk, now, account, ref),
        )
        if end == total:
            data = db.execute(
                "SELECT data FROM transfers WHERE account=? AND digest=?", (account, ref)
            ).fetchone()[0]
            # A failed final validation rolls back this transaction, preserving
            # only the earlier partial transfer; it never becomes a usable ref.
            if hashlib.sha256(data).hexdigest() != ref:
                raise HTTPException(422, "یکپارچگی تصویر تأیید نشد.")
            try:
                decode(data)
            except ImageInputError as exc:
                raise HTTPException(422, str(exc)) from None
            db.execute(
                "UPDATE transfers SET ready=1 WHERE account=? AND digest=?", (account, ref)
            )
        return {"offset": end, "ready": end == total}


@router.put("/{ref}")
async def upload(
    ref: str,
    request: Request,
    offset: Annotated[int, Query(ge=0, le=MAX_BYTES)],
    total: Annotated[int, Query(ge=1, le=MAX_BYTES)],
):
    check_ref(ref)
    if request.headers.get("content-type", "").split(";")[0] != "application/octet-stream":
        raise HTTPException(415, "فرمت انتقال معتبر نیست.")
    chunk = bytearray()
    async for part in request.stream():
        if len(chunk) + len(part) > MAX_CHUNK:
            raise HTTPException(413, "قطعهٔ تصویر بیش از حد بزرگ است.")
        chunk.extend(part)
    if not chunk or offset + len(chunk) > total:
        raise HTTPException(422, "اندازهٔ قطعه معتبر نیست.")
    sample = sample_bytes(ref)
    if sample is not None:
        return {"offset": len(sample), "ready": True}
    return await run_in_threadpool(
        append_chunk, request.state.account, ref, offset, total, bytes(chunk)
    )


def resolve_upload(account, upload_file, ref, *, required=False):
    """Reuse the existing decode/format checks on either transport."""
    if upload_file is not None and ref is not None:
        raise HTTPException(422, "فقط یک منبع تصویر انتخاب کن.")
    if ref is None:
        if required and upload_file is None:
            raise HTTPException(422, "تصویر را انتخاب کن.")
        return upload_file
    check_ref(ref)
    data = sample_bytes(ref)
    if data is None:
        with cache_db() as db:
            row = db.execute(
                """SELECT data FROM transfers
                   WHERE account=? AND digest=? AND ready=1 AND touched>=?""",
                (account, ref, time.time() - TTL),
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE transfers SET touched=? WHERE account=? AND digest=?",
                    (time.time(), account, ref),
                )
        if not row:
            raise HTTPException(404, "انتقال تصویر کامل نشده یا منقضی شده. دوباره تلاش کن.")
        data = row[0]
    return UploadFile(file=BytesIO(data), filename="transfer")
