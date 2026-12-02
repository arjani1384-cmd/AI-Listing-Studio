"""Phone verification storage and delivery for free quotas."""

import hashlib
import hmac
import os
import re
import secrets
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .history import history_db

CODE_TTL = 300
SEND_WINDOW = 600
MAX_ATTEMPTS = 5
VERIFY_REQUIRED = "PHONE_VERIFICATION_REQUIRED"


def enabled():
    return os.getenv("STUDIO_PHONE_MODE", "off") != "off"


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS verified_phones (
        account INTEGER PRIMARY KEY, digest TEXT NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS verified_phones_digest ON verified_phones(digest)")
    db.execute("""CREATE TABLE IF NOT EXISTS phone_challenges (
        account INTEGER PRIMARY KEY, phone TEXT NOT NULL, nonce TEXT NOT NULL,
        code TEXT NOT NULL, expires REAL NOT NULL, attempts INTEGER NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS phone_sends (
        account INTEGER NOT NULL, phone TEXT NOT NULL, created REAL NOT NULL
    )""")


def phone_for(db, account):
    row = db.execute("SELECT digest FROM verified_phones WHERE account=?", (account,)).fetchone()
    return row[0] if row else None


def normalize(number):
    number = number.strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    number = re.sub(r"[\s()-]", "", number)
    if number.startswith("0098"):
        number = "+" + number[2:]
    elif number.startswith("09"):
        number = "+98" + number[1:]
    if not re.fullmatch(r"\+989[0-9]{9}", number):
        raise HTTPException(422, "شمارهٔ موبایل ایران را وارد کن.")
    return number


def sign(secret, value):
    return hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()


def configuration():
    mode = os.getenv("STUDIO_PHONE_MODE", "off")
    secret = os.getenv("STUDIO_PHONE_SECRET", "").encode()
    url = os.getenv("STUDIO_SMS_WEBHOOK_URL", "")
    token = os.getenv("STUDIO_SMS_WEBHOOK_TOKEN", "")
    if mode == "off":
        raise HTTPException(404)
    if len(secret) < 32 or (
        mode != "demo" and (mode != "webhook" or not url.startswith("https://") or not token)
    ):
        raise HTTPException(503, "سرویس تأیید شماره هنوز تنظیم نشده.")
    return mode, secret, url, token


def deliver(mode, url, token, phone, code):
    if mode == "demo":
        print(f"Studio demo verification code: {code}", flush=True)
        return
    try:
        response = httpx.post(
            url,
            json={"phone": phone, "code": code, "expiresIn": CODE_TTL},
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(503, "ارسال پیامک انجام نشد. کمی بعد دوباره تلاش کن.") from None


class SendRequest(BaseModel):
    phone: str = Field(max_length=32)


class VerifyRequest(BaseModel):
    code: str = Field(max_length=6, pattern=r"^[0-9]{6}$")


def send_code(body: SendRequest, request: Request):
    mode, secret, url, token = configuration()
    phone = normalize(body.phone)
    digest = sign(secret, "phone:" + phone)
    account = request.state.account
    now = time.time()
    code = f"{secrets.randbelow(1_000_000):06d}"
    nonce = secrets.token_hex(16)
    with history_db(registry=True) as db:
        tables(db)
        db.execute("BEGIN IMMEDIATE")
        if phone_for(db, account):
            raise HTTPException(409, "شمارهٔ این حساب قبلاً تأیید شده.")
        db.execute("DELETE FROM phone_sends WHERE created <= ?", (now - SEND_WINDOW,))
        db.execute("DELETE FROM phone_challenges WHERE expires <= ?", (now,))
        recent = db.execute(
            "SELECT count(*), max(created) FROM phone_sends WHERE account=? OR phone=?",
            (account, digest),
        ).fetchone()
        total = db.execute("SELECT count(*) FROM phone_sends").fetchone()[0]
        if recent[0] >= 3 or (recent[1] and recent[1] > now - 60) or total >= 30:
            raise HTTPException(429, "برای ارسال دوباره کمی صبر کن.")
        db.execute("INSERT INTO phone_sends VALUES (?, ?, ?)", (account, digest, now))
        db.execute(
            "INSERT OR REPLACE INTO phone_challenges VALUES (?, ?, ?, ?, ?, 0)",
            (account, digest, nonce, sign(secret, f"otp:{nonce}:{code}"), now + CODE_TTL),
        )
    deliver(mode, url, token, phone, code)
    return Response(status_code=204)


def verify_code(body: VerifyRequest, request: Request):
    _, secret, _, _ = configuration()
    account = request.state.account
    with history_db(registry=True) as db:
        tables(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT phone, nonce, code, expires, attempts FROM phone_challenges WHERE account=?",
            (account,),
        ).fetchone()
        if not row or row[3] <= time.time() or row[4] >= MAX_ATTEMPTS:
            raise HTTPException(422, "کد معتبر نیست. یک کد تازه بگیر.")
        verified = hmac.compare_digest(row[2], sign(secret, f"otp:{row[1]}:{body.code}"))
        if verified:
            db.execute("INSERT INTO verified_phones VALUES (?, ?)", (account, row[0]))
            db.execute("DELETE FROM phone_challenges WHERE account=?", (account,))
        else:
            db.execute(
                "UPDATE phone_challenges SET attempts=attempts+1 WHERE account=?", (account,)
            )
    if not verified:
        raise HTTPException(422, "کد تأیید درست نیست.")
    return Response(status_code=204)


def create_router(require_session):
    router = APIRouter(prefix="/api/phone", dependencies=[Depends(require_session)])
    router.post("/send", status_code=204)(send_code)
    router.post("/verify", status_code=204)(verify_code)
    return router
