"""Persistent history for the local, single-user application."""

import os
import sqlite3
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError

from .images import MAX_BYTES, ImageInputError, decode
from .listings import Price, Seller

router = APIRouter(prefix="/api/history")
ROOT = Path(__file__).resolve().parents[1]


class HistoryEdit(BaseModel):
    field: Literal["title", "description", "featureText"]
    value: Annotated[str, Field(max_length=3000)]


ReferencePrice = Annotated[int, Field(strict=True, ge=1, le=1_000_000_000_000)]


class ReferencePriceEdit(BaseModel):
    field: Literal["reference_price_toman"]
    value: ReferencePrice | None


class HistoricalSample(BaseModel):
    label: str
    price: int
    url: HttpUrl


class HistoricalReference(BaseModel):
    median: int
    min: int
    max: int
    checked_on: str
    notice: str
    samples: list[HistoricalSample]


class SavedSeller(Seller):
    model_config = ConfigDict(str_strip_whitespace=False)


class HistoryItem(BaseModel):
    id: UUID
    createdAt: Annotated[int, Field(ge=0, le=8_640_000_000_000_000)]
    title: Annotated[str, Field(max_length=270)]
    description: Annotated[str, Field(max_length=3000)]
    featureText: Annotated[str, Field(max_length=2000)]
    questions: list[str]
    details: SavedSeller | None = None
    hasImage: bool = False
    hasStudio: bool = False
    demo: bool = False
    reference_price_toman: ReferencePrice | None = None
    price: Price | None = None
    price_status: str = "unavailable"
    price_disclaimer: str = ""
    priceSearchUrl: HttpUrl | None = None
    historical_price_reference: HistoricalReference | None = None


@contextmanager
def history_db():
    path = Path(os.getenv("LISTING_HISTORY_DB") or ROOT / "data" / "history.sqlite3")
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
            ORDER BY created_at DESC, rowid DESC
        """).fetchall()
    return [HistoryItem.model_validate_json(row[0]) for row in rows]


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
                        update={"hasImage": False, "hasStudio": False}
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
    record: Annotated[str, Form()],
    original: Annotated[UploadFile, File()],
    studio: Annotated[UploadFile | None, File()] = None,
    target_id: UUID | None = None,
):
    try:
        item = HistoryItem.model_validate_json(record)
    except ValidationError:
        raise HTTPException(422, "اطلاعات آگهی معتبر نیست.") from None
    if item.details is None:
        raise HTTPException(422, "جزئیات فرم آگهی ثبت نشده است.")
    if target_id is not None and target_id != item.id:
        raise HTTPException(422, "شناسهٔ آگهی با مسیر درخواست یکسان نیست.")
    item_id = str(item.id)
    photos = [(item_id, "original", *read_photo(original))]
    if studio is not None:
        photos.append((item_id, "studio", *read_photo(studio, studio=True)))
    item.hasImage = True
    item.hasStudio = studio is not None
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
                "SELECT created_at FROM listing_history WHERE id = ? AND payload IS NOT NULL",
                (item_id,),
            ).fetchone()
            if row is None:
                raise HTTPException(404, "آگهی در تاریخچه پیدا نشد.")
            item.createdAt = row[0]
            db.execute(
                "UPDATE listing_history SET payload = ? WHERE id = ?",
                (item.model_dump_json(), item_id),
            )
            db.execute("DELETE FROM listing_photos WHERE id = ?", (item_id,))
        db.executemany("INSERT INTO listing_photos VALUES (?, ?, ?, ?)", photos)
    return Response(status_code=204)


@router.put("/{item_id}/studio", status_code=204)
def save_studio(item_id: UUID, photo: Annotated[UploadFile, File()]):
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


@router.patch("/{item_id}", status_code=204)
def edit_history(item_id: UUID, edit: HistoryEdit | ReferencePriceEdit):
    limits = {"title": 270, "description": 3000, "featureText": 2000}
    if isinstance(edit, HistoryEdit) and len(edit.value) > limits[edit.field]:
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
