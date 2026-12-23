"""Persistent history for the local, single-user application."""

import os
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .images import MAX_BYTES, ImageInputError, decode, encode
from .listings import Seller
from .transfers import resolve_upload

router = APIRouter(prefix="/api/history")
ROOT = Path(__file__).resolve().parents[1]


class HistoryEdit(BaseModel):
    field: Literal["title", "description", "featureText"]
    value: Annotated[str, Field(max_length=3000)]


class SavedSeller(Seller):
    model_config = ConfigDict(str_strip_whitespace=False)


class HistoryItem(BaseModel):
    id: UUID
    createdAt: Annotated[int, Field(ge=0, le=8_640_000_000_000_000)]
    # Older records do not have this field. Keep their creation dates intact.
    updatedAt: Annotated[int, Field(ge=0, le=8_640_000_000_000_000)] | None = None
    title: Annotated[str, Field(max_length=270)]
    description: Annotated[str, Field(max_length=3000)]
    featureText: Annotated[str, Field(max_length=2000)]
    missing_information: list[Annotated[str, Field(max_length=300)]] = Field(
        default_factory=list, max_length=5
    )
    details: SavedSeller | None = None
    hasImage: bool = False
    hasStudio: bool = False
    demo: bool = False


history_partition = ContextVar("history_partition", default=0)


def history_path(partition):
    path = Path(os.getenv("LISTING_HISTORY_DB") or ROOT / "data" / "history.sqlite3")
    if partition:
        return path.with_name(f"{path.name}.account-{partition}.sqlite3")
    return path


@contextmanager
def history_db(*, registry=False):
    path = history_path(0 if registry else history_partition.get())
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS listing_history (
                id TEXT PRIMARY KEY,
                created_at INTEGER NOT NULL,
                payload TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS listing_photos (
                id TEXT NOT NULL,
                kind TEXT NOT NULL,
                content BLOB NOT NULL,
                media_type TEXT NOT NULL,
                PRIMARY KEY (id, kind)
            )
        """)
        yield db


@router.get("", response_model=list[HistoryItem])
def get_history():
    with history_db() as db:
        rows = db.execute("""
            SELECT payload FROM listing_history WHERE payload IS NOT NULL
            ORDER BY coalesce(json_extract(payload, '$.updatedAt'), created_at) DESC, rowid DESC
        """).fetchall()
    return [HistoryItem.model_validate_json(row[0]) for row in rows]


def normalize_search(text: str | None) -> str:
    return " ".join(
        (text or "").casefold().replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ").split()
    )


@router.get("/archive")
def search_archive(
    q: str = Query("", max_length=100),
    group: str = Query("", max_length=40),
    kind: str = Query("", max_length=40),
    offset: int = Query(0, ge=0),
):
    page_size = 20
    with history_db() as db:
        db.create_function("search_text", 1, normalize_search, deterministic=True)
        rows = db.execute(
            """SELECT payload FROM listing_history
               WHERE payload IS NOT NULL
                 AND (:group = '' OR json_extract(payload, '$.details.categoryGroup') = :group)
                 AND (:kind = '' OR json_extract(payload, '$.details.categoryType') = :kind)
                 AND (:q = '' OR instr(search_text(json_extract(payload, '$.title')), :q) > 0
                      OR instr(search_text(json_extract(payload, '$.details.brand')), :q) > 0
                      OR instr(search_text(json_extract(payload, '$.details.model')), :q) > 0
                      OR instr(search_text(json_extract(payload, '$.details.category')), :q) > 0)
               ORDER BY coalesce(json_extract(payload, '$.updatedAt'), created_at) DESC, rowid DESC
               LIMIT :limit OFFSET :offset""",
            {
                "q": normalize_search(q),
                "group": group,
                "kind": kind,
                "limit": page_size + 1,
                "offset": offset,
            },
        ).fetchall()
    return {
        "items": [HistoryItem.model_validate_json(row[0]) for row in rows[:page_size]],
        "nextOffset": offset + page_size if len(rows) > page_size else None,
    }


@router.post("", status_code=204)
def import_history(items: list[HistoryItem]):
    with history_db() as db:
        db.executemany(
            "INSERT OR IGNORE INTO listing_history VALUES (?, ?, ?)",
            [
                (
                    str(item.id),
                    item.createdAt,
                    item.model_copy(
                        update={"hasImage": False, "hasStudio": False, "updatedAt": None}
                    ).model_dump_json(),
                )
                for item in items
            ],
        )
    return Response(status_code=204)


def read_photo(upload: UploadFile, *, studio: bool = False) -> tuple[bytes, str]:
    content = upload.file.read(MAX_BYTES + 1)
    try:
        decode(content)
    except ImageInputError as exc:
        raise HTTPException(422, str(exc)) from None
    with Image.open(BytesIO(content)) as image:
        if studio and image.format != "PNG":
            raise HTTPException(422, "تصویر استودیویی باید PNG باشد.")
        return content, Image.MIME[image.format]


@router.post("/with-photos", status_code=204)
@router.put("/{target_id}/with-photos", status_code=204)
def save_history(
    request: Request,
    record: Annotated[str, Form()],
    original: Annotated[UploadFile | None, File()] = None,
    studio: Annotated[UploadFile | None, File()] = None,
    target_id: UUID | None = None,
    original_ref: Annotated[str | None, Form()] = None,
    studio_ref: Annotated[str | None, Form()] = None,
    create_if_missing: bool = False,
):
    try:
        item = HistoryItem.model_validate_json(record)
    except ValidationError:
        raise HTTPException(422, "اطلاعات آگهی معتبر نیست.") from None
    if item.details is None:
        raise HTTPException(422, "جزئیات فرم آگهی ثبت نشده است.")
    if target_id is not None and target_id != item.id:
        raise HTTPException(422, "شناسهٔ آگهی با مسیر درخواست یکسان نیست.")
    if create_if_missing and target_id is None:
        raise HTTPException(422, "شناسهٔ آگهی برای ذخیره لازم است.")
    item_id = str(item.id)
    original = resolve_upload(request.state.account, original, original_ref, required=True)
    studio = resolve_upload(request.state.account, studio, studio_ref)
    photos = [(item_id, "original", *read_photo(original))]
    if studio is not None:
        photos.append((item_id, "studio", *read_photo(studio, studio=True)))
    item.hasImage = True
    item.hasStudio = studio is not None
    # The server owns the regeneration timestamp, not the incoming browser.
    item.updatedAt = None
    with history_db() as db:
        if target_id is None:
            inserted = db.execute(
                "INSERT OR IGNORE INTO listing_history VALUES (?, ?, ?)",
                (item_id, item.createdAt, item.model_dump_json()),
            )
            if not inserted.rowcount:
                return Response(status_code=204)
        else:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT created_at, payload FROM listing_history WHERE id = ?",
                (item_id,),
            ).fetchone()
            if row is None:
                if not create_if_missing:
                    raise HTTPException(404, "آگهی در تاریخچه پیدا نشد.")
                # A new draft uses its stable UUID for the first history write.
                db.execute(
                    "INSERT INTO listing_history VALUES (?, ?, ?)",
                    (item_id, item.createdAt, item.model_dump_json()),
                )
            else:
                # Do not recreate a deliberately deleted history item, even on retry.
                if not row[1]:
                    raise HTTPException(404, "آگهی در تاریخچه پیدا نشد.")
                previous = HistoryItem.model_validate_json(row[1])
                item.createdAt = row[0]
                # Update the same record; only a committed save affects ordering.
                # A clock adjustment must not move this record back in time.
                item.updatedAt = max(
                    time.time_ns() // 1_000_000, item.createdAt, previous.updatedAt or 0
                )
                db.execute(
                    "UPDATE listing_history SET payload = ? WHERE id = ?",
                    (item.model_dump_json(), item_id),
                )
                db.execute("DELETE FROM listing_photos WHERE id = ?", (item_id,))
        db.executemany("INSERT INTO listing_photos VALUES (?, ?, ?, ?)", photos)
    return Response(status_code=204)


@router.put("/{item_id}/studio", status_code=204)
def save_studio(
    item_id: UUID,
    request: Request,
    photo: Annotated[UploadFile | None, File()] = None,
    photo_ref: Annotated[str | None, Form()] = None,
):
    photo = resolve_upload(request.state.account, photo, photo_ref, required=True)
    content, media_type = read_photo(photo, studio=True)
    with history_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT payload FROM listing_history WHERE id = ?", (str(item_id),)
        ).fetchone()
        if row is None or row[0] is None:
            raise HTTPException(404, "History item not found")
        item = HistoryItem.model_validate_json(row[0])
        item.hasStudio = True
        db.execute(
            "INSERT OR REPLACE INTO listing_photos VALUES (?, 'studio', ?, ?)",
            (str(item_id), content, media_type),
        )
        db.execute(
            "UPDATE listing_history SET payload = ? WHERE id = ?",
            (item.model_dump_json(), str(item_id)),
        )
    return Response(status_code=204)


@router.get("/{item_id}/photos/{kind}")
def get_photo(item_id: UUID, kind: Literal["original", "studio"]):
    with history_db() as db:
        row = db.execute(
            "SELECT content, media_type FROM listing_photos WHERE id = ? AND kind = ?",
            (str(item_id), kind),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "History photo not found")
    return Response(row[0], media_type=row[1], headers={"Cache-Control": "no-store"})


@router.get("/{item_id}/thumbnail")
def get_thumbnail(item_id: UUID):
    with history_db() as db:
        row = db.execute(
            """SELECT content FROM listing_photos WHERE id = ?
               ORDER BY CASE kind WHEN 'studio' THEN 0 ELSE 1 END LIMIT 1""",
            (str(item_id),),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "History photo not found")
    try:
        thumb = ImageOps.fit(decode(row[0]), (96, 96), Image.Resampling.LANCZOS)
    except ImageInputError:
        raise HTTPException(404, "History photo unavailable") from None
    return Response(
        encode(thumb, "WEBP"), media_type="image/webp", headers={"Cache-Control": "no-store"}
    )


@router.patch("/{item_id}", status_code=204)
def edit_history(item_id: UUID, edit: HistoryEdit):
    limits = {"title": 270, "description": 3000, "featureText": 2000}
    if len(edit.value) > limits[edit.field]:
        raise HTTPException(422, "History field is too long")
    with history_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT payload FROM listing_history WHERE id = ?", (str(item_id),)
        ).fetchone()
        if row is None or row[0] is None:
            raise HTTPException(404, "History item not found")
        item = HistoryItem.model_validate_json(row[0])
        setattr(item, edit.field, edit.value)
        db.execute(
            "UPDATE listing_history SET payload = ? WHERE id = ?",
            (item.model_dump_json(), str(item_id)),
        )
    return Response(status_code=204)


@router.delete("/{item_id}", status_code=204)
def delete_history(item_id: UUID):
    with history_db() as db:
        # Keep the ID so a legacy browser cannot re-import a deleted listing.
        db.execute("UPDATE listing_history SET payload = NULL WHERE id = ?", (str(item_id),))
        db.execute("DELETE FROM listing_photos WHERE id = ?", (str(item_id),))
    return Response(status_code=204)
