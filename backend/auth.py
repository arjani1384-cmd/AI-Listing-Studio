"""Local owner account and session management."""

import hashlib
import os
import secrets
import sqlite3
from collections import deque
from threading import Lock
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from PIL import Image, ImageOps
from pydantic import BaseModel, Field

from . import images, plans
from .history import history_db, history_partition, history_path

router = APIRouter(prefix="/api/auth")
COOKIE_NAME = "listing_studio_session"
SESSION_SECONDS = 8 * 60 * 60
sessions: dict[str, tuple[float, int, str]] = {}
sessions_lock = Lock()


attempts: deque[float] = deque()


class Login(BaseModel):
    username: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{3,32}$")]
    password: Annotated[str, Field(min_length=1, max_length=256)]


class Registration(Login):
    password: Annotated[str, Field(min_length=8, max_length=256)]


def prepare_accounts(db):
    db.execute("BEGIN IMMEDIATE")
    db.execute("""CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE,
        salt BLOB NOT NULL, password_hash BLOB NOT NULL)""")
    if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
        return
    old_table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_owner'"
    ).fetchone()
    if old_table:
        db.execute("""INSERT INTO accounts SELECT id, username, salt, password_hash
                      FROM studio_owner""")
        if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            return
    legacy = os.getenv("STUDIO_PASSWORD")
    if legacy:
        salt = secrets.token_bytes(16)
        db.execute(
            "INSERT INTO accounts VALUES (1, 'studio', ?, ?)", (salt, hash_password(legacy, salt))
        )


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024 * 1024)


def limit_attempts():
    now = monotonic()
    with sessions_lock:
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 5:
            raise HTTPException(429, "کمی صبر کن و دوباره تلاش کن.", headers={"Retry-After": "60"})
        attempts.append(now)


def current_session(request: Request) -> tuple[float, int, str] | None:
    token = request.cookies.get(COOKIE_NAME, "")
    with sessions_lock:
        session = sessions.get(token)
    return session if session and session[0] > monotonic() else None


def is_admin(account_id: int) -> bool:
    return os.getenv("STUDIO_ADMIN_ACCOUNT_ID", "").strip() == str(account_id)


async def require_session(request: Request):
    session = current_session(request)
    if session is None:
        raise HTTPException(401, "ابتدا وارد حساب شو.")
    _, account_id, _ = session
    expected_account = request.headers.get("x-studio-account")
    if expected_account is not None and expected_account != str(account_id):
        raise HTTPException(403, "نشست حساب تغییر کرده.")
    request.state.account = account_id
    history_partition.set(0 if account_id == 1 else account_id)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_same_origin(request)


def configured_public_origin() -> str | None:
    """Return the trusted external origin, or None for local development."""
    origin = os.getenv("STUDIO_PUBLIC_ORIGIN", "").strip()
    if not origin:
        return None
    error = "STUDIO_PUBLIC_ORIGIN must be a canonical HTTPS origin without a path."
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:
        raise RuntimeError(error) from None
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or origin != f"https://{parts.netloc}"
        or any(char.isspace() for char in origin)
        or port == 0
    ):
        raise RuntimeError(error)
    return origin


def require_same_origin(request: Request):
    origin = request.headers.get("origin")
    public_origin = configured_public_origin()
    if public_origin is not None:
        valid = origin == public_origin
    else:
        valid = not origin or origin == f"{request.url.scheme}://{request.url.netloc}"
    if not valid:
        raise HTTPException(403, "مبدأ درخواست معتبر نیست.")


def guest_history_count(guest):
    path = history_path(-guest)
    if not path.is_file():
        return 0
    with history_db(registry=True) as db:
        db.execute("ATTACH DATABASE ? AS guest_store", (str(path),))
        return db.execute(
            "SELECT count(*) FROM guest_store.listing_history WHERE payload IS NOT NULL"
        ).fetchone()[0]


@router.post("/import-guest-history", dependencies=[Depends(require_session)])
def import_guest_history(request: Request):
    guest = plans.guest_id(request)
    if not guest or not history_path(-guest).is_file():
        return {"moved": 0}
    with history_db() as db:
        db.execute("ATTACH DATABASE ? AS guest_store", (str(history_path(-guest)),))
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TEMP TABLE incoming AS SELECT id FROM guest_store.listing_history
                      WHERE payload IS NOT NULL AND id NOT IN (SELECT id FROM main.listing_history)""")
        moved = db.execute("""INSERT INTO main.listing_history SELECT * FROM guest_store.listing_history
                              WHERE id IN (SELECT id FROM incoming)""").rowcount
        db.execute("""INSERT INTO main.listing_photos SELECT * FROM guest_store.listing_photos
                      WHERE id IN (SELECT id FROM incoming)""")
        db.execute("DELETE FROM guest_store.listing_photos WHERE id IN (SELECT id FROM incoming)")
        db.execute(
            "UPDATE guest_store.listing_history SET payload=NULL WHERE id IN (SELECT id FROM incoming)"
        )
    return {"moved": moved}


@router.get("/session")
def session_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    session = current_session(request)
    if session is None:
        return {"authenticated": False}
    _, account_id, username = session
    guest = plans.guest_id(request)
    return {
        "authenticated": True,
        "guestHistoryCount": guest_history_count(guest) if guest is not None else 0,
        "accountId": account_id,
        "isAdmin": is_admin(account_id),
        "username": username,
        **plans.allowance(account_id),
    }


AVATAR_MAX_BYTES = 5 * 1024 * 1024


def prepare_avatars(db):
    db.execute("""CREATE TABLE IF NOT EXISTS account_avatars (
        account_id INTEGER PRIMARY KEY, content BLOB NOT NULL)""")


def avatar_response(account_id: int):
    with history_db(registry=True) as db:
        prepare_avatars(db)
        row = db.execute(
            "SELECT content FROM account_avatars WHERE account_id = ?", (account_id,)
        ).fetchone()
    headers = {"Cache-Control": "no-store"}
    if row is None:
        return Response(status_code=204, headers=headers)
    return Response(row[0], media_type="image/png", headers=headers)


@router.get("/avatar", dependencies=[Depends(require_session)])
def get_avatar(request: Request):
    return avatar_response(request.state.account)


@router.put("/avatar", dependencies=[Depends(require_session)])
def save_avatar(request: Request, image: Annotated[UploadFile, File()]):
    data = image.file.read(AVATAR_MAX_BYTES + 1)
    if len(data) > AVATAR_MAX_BYTES:
        raise HTTPException(413, "حجم عکس پروفایل باید حداکثر ۵ مگابایت باشد.")
    try:
        avatar = ImageOps.fit(images.decode(data), (192, 192), Image.Resampling.LANCZOS)
    except images.ImageInputError as exc:
        raise HTTPException(422, str(exc)) from exc

    content = images.encode(avatar)
    with history_db(registry=True) as db:
        prepare_avatars(db)
        db.execute(
            """INSERT INTO account_avatars (account_id, content) VALUES (?, ?)
               ON CONFLICT(account_id) DO UPDATE SET content = excluded.content""",
            (request.state.account, content),
        )
    return Response(content, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/register", status_code=204)
def register(body: Registration, request: Request):
    require_same_origin(request)
    limit_attempts()
    salt = secrets.token_bytes(16)
    digest = hash_password(body.password, salt)
    with history_db(registry=True) as db:
        prepare_accounts(db)
        try:
            cursor = db.execute(
                "INSERT INTO accounts (username, salt, password_hash) VALUES (?, ?, ?)",
                (body.username.lower(), salt, digest),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است.") from None
        account_id = cursor.lastrowid
    return start_session(request, account_id, body.username)


@router.post("/login", status_code=204)
def login(body: Login, request: Request):
    require_same_origin(request)
    limit_attempts()
    with history_db(registry=True) as db:
        prepare_accounts(db)
        account = db.execute(
            "SELECT id, salt, password_hash FROM accounts WHERE username = ?",
            (body.username.lower(),),
        ).fetchone()
    if not account or not secrets.compare_digest(
        hash_password(body.password, account[1]), account[2]
    ):
        raise HTTPException(401, "نام کاربری یا گذرواژه درست نیست.")
    return start_session(request, account[0], body.username)


def start_session(request: Request, account_id: int, username: str):
    token = secrets.token_urlsafe(32)
    with sessions_lock:
        now = monotonic()
        for expired in [key for key, (expires, _, _) in sessions.items() if expires <= now]:
            del sessions[expired]
        sessions.pop(request.cookies.get(COOKIE_NAME, ""), None)
        sessions[token] = (now + SESSION_SECONDS, account_id, username)
    response = Response(status_code=204)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="strict",
        secure=configured_public_origin() is not None or request.url.scheme == "https",
    )
    return response


@router.post("/logout", status_code=204)
def logout(request: Request):
    require_same_origin(request)
    with sessions_lock:
        sessions.pop(request.cookies.get(COOKIE_NAME, ""), None)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME)
    return response
