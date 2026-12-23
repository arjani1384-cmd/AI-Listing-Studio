"""Account-scoped listing drafts and their uploaded images."""

import json
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from .history import history_db, read_photo
from .transfers import resolve_upload

router = APIRouter(prefix="/api/drafts")


class DraftDetails(BaseModel):
    # Drafts can contain incomplete or temporarily inconsistent form entries.
    category: str = Field("", max_length=100)
    categoryGroup: str = Field("", max_length=40)
    categoryType: str = Field("", max_length=40)
    brand: str = Field("", max_length=80)
    model: str = Field("", max_length=80)
    condition: Literal["", "unknown", "new", "like_new", "used", "for_parts"] = ""
    city: str = Field("", max_length=80)
    notes: str = Field("", max_length=1500)


class StudioSettings(BaseModel):
    background: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    margin: int = Field(ge=4, le=25)


class DraftInput(BaseModel):
    details: DraftDetails
    updatedAt: int = Field(ge=0, le=8_640_000_000_000_000)
    studioSettings: StudioSettings | None = None
    version: UUID | None = None
    writeVersion: UUID | None = None


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS listing_drafts (
        id TEXT PRIMARY KEY, version TEXT NOT NULL, payload TEXT,
        original BLOB, original_type TEXT, studio BLOB, cutout BLOB
    )""")


@router.get("")
def list_drafts(response: Response):
    response.headers["Cache-Control"] = "no-store"
    with history_db() as db:
        prepare(db)
        rows = db.execute(
            """SELECT id, version, payload, original IS NOT NULL, studio IS NOT NULL,
                      cutout IS NOT NULL FROM listing_drafts WHERE payload IS NOT NULL"""
        ).fetchall()
    return [
        {
            **json.loads(payload),
            "id": key,
            "version": version,
            "hasImage": bool(original),
            "hasStudio": bool(studio),
            "hasCutout": bool(cutout),
        }
        for key, version, payload, original, studio, cutout in rows
    ]


def check_draft_account(request: Request):
    expected = request.headers.get("x-draft-account")
    if expected is not None and expected != str(request.state.account):
        raise HTTPException(403, "نشست حساب تغییر کرده.")


@router.put("/{draft_id}")
def put_draft(
    draft_id: UUID,
    request: Request,
    record: Annotated[str, Form(max_length=12000)],
    original: Annotated[UploadFile | None, File()] = None,
    studio: Annotated[UploadFile | None, File()] = None,
    cutout: Annotated[UploadFile | None, File()] = None,
    original_ref: Annotated[str | None, Form()] = None,
    studio_ref: Annotated[str | None, Form()] = None,
    cutout_ref: Annotated[str | None, Form()] = None,
):
    check_draft_account(request)
    try:
        draft = DraftInput.model_validate_json(record)
    except ValidationError:
        raise HTTPException(422, "اطلاعات پیش‌نویس معتبر نیست.") from None
    original = resolve_upload(request.state.account, original, original_ref)
    studio = resolve_upload(request.state.account, studio, studio_ref)
    cutout = resolve_upload(request.state.account, cutout, cutout_ref)
    original_bytes, original_type = read_photo(original) if original else (None, None)
    studio_bytes = read_photo(studio, studio=True)[0] if studio else None
    cutout_bytes = read_photo(cutout, studio=True)[0] if cutout else None
    version = str(draft.writeVersion or uuid4())
    payload = draft.model_dump_json(exclude={"version", "writeVersion"})
    with history_db() as db:
        prepare(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT version, payload IS NOT NULL FROM listing_drafts WHERE id=?", (str(draft_id),)
        ).fetchone()
        # Replaying an interrupted upload is safe: never rewrite a committed version.
        if draft.writeVersion and row and row[1] and row[0] == version:
            return {"version": version}
        if (row and (not row[1] or row[0] != str(draft.version))) or (not row and draft.version):
            raise HTTPException(409, "پیش‌نویس در دستگاه دیگری تغییر کرده.")
        db.execute(
            "INSERT OR REPLACE INTO listing_drafts VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                str(draft_id),
                version,
                payload,
                original_bytes,
                original_type,
                studio_bytes,
                cutout_bytes,
            ),
        )
    return {"version": version}


@router.get("/{draft_id}/photos/{kind}")
def draft_photo(
    draft_id: UUID, kind: Literal["original", "studio", "cutout"], version: UUID | None = None
):
    columns = {
        "original": "original, original_type",
        "studio": "studio, 'image/png'",
        "cutout": "cutout, 'image/png'",
    }
    with history_db() as db:
        prepare(db)
        row = db.execute(
            f"""SELECT {columns[kind]} FROM listing_drafts
                WHERE id=? AND payload IS NOT NULL AND (? IS NULL OR version=?)""",
            (str(draft_id), version and str(version), version and str(version)),
        ).fetchone()
    if not row or row[0] is None:
        raise HTTPException(404, "عکس پیش‌نویس پیدا نشد.")
    return Response(row[0], media_type=row[1], headers={"Cache-Control": "no-store"})


@router.delete("/{draft_id}", status_code=204)
def delete_draft(draft_id: UUID, request: Request, version: UUID | None = None):
    check_draft_account(request)
    with history_db() as db:
        prepare(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT version, payload IS NOT NULL FROM listing_drafts WHERE id=?", (str(draft_id),)
        ).fetchone()
        if row and row[1] and row[0] != str(version):
            raise HTTPException(409, "پیش‌نویس در دستگاه دیگری تغییر کرده.")
        # Keep a lightweight marker so a stale offline upload cannot resurrect this ID.
        db.execute(
            "INSERT OR REPLACE INTO listing_drafts (id, version) VALUES (?, ?)",
            (str(draft_id), str(uuid4())),
        )
    return Response(status_code=204)
