"""Password gate for the single-user studio."""

import os
import secrets
from threading import Lock
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/auth")
COOKIE_NAME = "listing_studio_session"
SESSION_SECONDS = 8 * 60 * 60
sessions: dict[str, float] = {}
sessions_lock = Lock()


class Login(BaseModel):
    password: Annotated[str, Field(max_length=256)]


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
    return {"authenticated": authenticated, "configured": bool(os.getenv("STUDIO_PASSWORD"))}


@router.post("/login", status_code=204)
def login(body: Login, request: Request):
    require_same_origin(request)
    password = os.getenv("STUDIO_PASSWORD")
    if not password:
        raise HTTPException(503, "ابتدا گذرواژهٔ برنامه را تنظیم کنید.")
    if not secrets.compare_digest(body.password.encode(), password.encode()):
        raise HTTPException(401, "گذرواژه نادرست است.")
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
