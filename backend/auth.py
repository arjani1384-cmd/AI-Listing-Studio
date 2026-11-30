"""Local owner account and session management."""

import hashlib
import os
import secrets
from collections import deque
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .history import history_db

router = APIRouter(prefix="/api/auth")
COOKIE_NAME = "listing_studio_session"
SESSION_SECONDS = 8 * 60 * 60
sessions: dict[str, float] = {}
sessions_lock = Lock()


attempts: deque[float] = deque()


class Login(BaseModel):
    username: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.-]{3,32}$")]
    password: Annotated[str, Field(min_length=8, max_length=256)]


class Setup(Login):
    previous_password: Annotated[str, Field(max_length=256)] = ""


def owner_db(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS studio_owner (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            username TEXT NOT NULL,
            salt BLOB NOT NULL,
            password_hash BLOB NOT NULL
        )
    """)


def owner():
    with history_db() as db:
        owner_db(db)
        return db.execute("SELECT username, salt, password_hash FROM studio_owner").fetchone()


def hash_password(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024 * 1024
    )


def limit_attempts():
    now = monotonic()
    with sessions_lock:
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 5:
            raise HTTPException(429, "کمی صبر کن و دوباره تلاش کن.", headers={"Retry-After": "60"})
        attempts.append(now)



def require_session(request: Request):
    token = request.cookies.get(COOKIE_NAME, "")
    with sessions_lock:
        valid = sessions.get(token, 0) > monotonic()
    if not valid:
        raise HTTPException(401, "ابتدا وارد برنامه شوید.")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_same_origin(request)


def require_same_origin(request: Request):
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "مبدأ درخواست معتبر نیست.")


@router.get("/session")
def session_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with sessions_lock:
        authenticated = sessions.get(request.cookies.get(COOKIE_NAME, ""), 0) > monotonic()
    account = owner()
    return {
        "authenticated": authenticated,
        "setupRequired": account is None,
        "legacyPasswordRequired": account is None and bool(os.getenv("STUDIO_PASSWORD")),
    }


@router.post("/setup", status_code=204)
def setup(body: Setup, request: Request):
    require_same_origin(request)
    if owner() is not None:
        raise HTTPException(409, "حساب استودیو قبلاً ساخته شده است.")
    limit_attempts()
    legacy = os.getenv("STUDIO_PASSWORD")
    if legacy and not secrets.compare_digest(body.previous_password.encode(), legacy.encode()):
        raise HTTPException(401, "گذرواژهٔ نسخهٔ قبلی درست نیست.")
    salt = secrets.token_bytes(16)
    digest = hash_password(body.password, salt)
    with history_db() as db:
        owner_db(db)
        result = db.execute(
            "INSERT OR IGNORE INTO studio_owner VALUES (1, ?, ?, ?)",
            (body.username.lower(), salt, digest),
        )
        if result.rowcount != 1:
            raise HTTPException(409, "حساب استودیو قبلاً ساخته شده است.")
    return start_session(request)


@router.post("/login", status_code=204)
def login(body: Login, request: Request):
    require_same_origin(request)
    account = owner()
    if account is None:
        raise HTTPException(409, "ابتدا حساب استودیو را بساز.")
    limit_attempts()
    username, salt, digest = account
    password_matches = secrets.compare_digest(hash_password(body.password, salt), digest)
    if body.username.lower() != username or not password_matches:
        raise HTTPException(401, "نام کاربری یا گذرواژه درست نیست.")
    return start_session(request)


def start_session(request: Request):
    token = secrets.token_urlsafe(32)
    with sessions_lock:
        now = monotonic()
        for expired in [key for key, expires in sessions.items() if expires <= now]:
            del sessions[expired]
        sessions.pop(request.cookies.get(COOKIE_NAME, ""), None)
        sessions[token] = now + SESSION_SECONDS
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
