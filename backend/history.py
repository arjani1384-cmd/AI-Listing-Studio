"""Persistent history for the local, single-user application."""

import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, HttpUrl

from .listings import Price

router = APIRouter(prefix="/api/history")
ROOT = Path(__file__).resolve().parents[1]


class HistoryEdit(BaseModel):
    field: Literal["title", "description", "featureText"]
    value: Annotated[str, Field(max_length=3000)]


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


class HistoryItem(BaseModel):
    id: UUID
    createdAt: Annotated[int, Field(ge=0, le=8_640_000_000_000_000)]
    title: Annotated[str, Field(max_length=270)]
    description: Annotated[str, Field(max_length=3000)]
    featureText: Annotated[str, Field(max_length=2000)]
    questions: list[str]
    demo: bool = False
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
            [(str(item.id), item.createdAt, item.model_dump_json()) for item in items],
        )
    return Response(status_code=204)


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
    return Response(status_code=204)
