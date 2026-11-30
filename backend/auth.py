"""Local owner account and session management."""

import hashlib
import os
import secrets
import sqlite3
from collections import deque
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import plans
from .history import history_db, history_partition, history_path

router = APIRouter(prefix="/api/auth")
COOKIE_NAME = "listing_studio_session"
SESSION_SECONDS = 8 * 60 * 60
sessions: dict[str, tuple[float, int]] = {}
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


async def require_session(request: Request):
    token = request.cookies.get(COOKIE_NAME, "")
    with sessions_lock:
        expires, account_id = sessions.get(token, (0, 0))
    guest = plans.guest_id(request)
    request.state.guest = guest
    request.state.account = account_id if expires > monotonic() else None
    if expires <= monotonic() and guest:
        account_id = -guest
    elif expires <= monotonic():
        raise HTTPException(401, "ابتدا وارد برنامه شوید.")
    history_partition.set(0 if account_id == 1 else account_id)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_same_origin(request)


def require_same_origin(request: Request):
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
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
    if not request.state.account:
        raise HTTPException(401, "ابتدا وارد حساب شو.")
    guest = request.state.guest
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
    with sessions_lock:
        expires, account_id = sessions.get(request.cookies.get(COOKIE_NAME, ""), (0, 0))
    authenticated = expires > monotonic()
    guest = plans.guest_id(request, response)
    return {
        "authenticated": authenticated,
        "guestHistoryCount": guest_history_count(guest) if authenticated else 0,
        "accountId": account_id if authenticated else -guest,
        **plans.allowance(guest, account_id if authenticated else None),
    }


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
    return start_session(request, account_id)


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
    return start_session(request, account[0])


def start_session(request: Request, account_id: int):
    guest = plans.guest_id(request)
    if guest:
        with history_db(registry=True) as db:
            db.execute(
                "UPDATE generations SET account=? WHERE guest=? AND account IS NULL",
                (account_id, guest),
            )
    token = secrets.token_urlsafe(32)
    with sessions_lock:
        now = monotonic()
        for expired in [key for key, (expires, _) in sessions.items() if expires <= now]:
            del sessions[expired]
        sessions.pop(request.cookies.get(COOKIE_NAME, ""), None)
        sessions[token] = (now + SESSION_SECONDS, account_id)
    response = Response(status_code=204)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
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
