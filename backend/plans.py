"""Persistent guest identities, rolling allowances and paid-through dates."""

import argparse
import hashlib
import os
import secrets
import time
from uuid import uuid4

from fastapi import HTTPException

from .history import history_db

MONTH = 30 * 86400
LIMIT = 3
COOKIE = "studio_guest"


PRICE = 99000


def demo_checkout():
    return os.getenv("STUDIO_DEMO_CHECKOUT") == "1"


def active_until(db, account):
    row = db.execute("SELECT until FROM subscriptions WHERE account=?", (account,)).fetchone()
    until = row[0] if row else 0
    if demo_checkout():
        trial = db.execute(
            "SELECT max(until) FROM demo_orders WHERE account=? AND status='paid'", (account,)
        ).fetchone()[0]
        until = max(until, trial or 0)
    return until


def tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS demo_orders
               (id TEXT PRIMARY KEY, account INTEGER, amount INTEGER, days INTEGER, status TEXT, until REAL)""")
    db.execute("CREATE TABLE IF NOT EXISTS guests (id INTEGER PRIMARY KEY, digest TEXT UNIQUE)")
    db.execute("""CREATE TABLE IF NOT EXISTS generations
               (id TEXT PRIMARY KEY, guest INTEGER, account INTEGER, created REAL, pending INTEGER)""")
    db.execute("CREATE TABLE IF NOT EXISTS generation_titles (id TEXT PRIMARY KEY, title TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS subscriptions (account INTEGER PRIMARY KEY, until REAL)")


def guest_id(request, response=None):
    token = request.cookies.get(COOKIE, "")
    with history_db(registry=True) as db:
        tables(db)
        row = db.execute(
            "SELECT id FROM guests WHERE digest=?", (hashlib.sha256(token.encode()).hexdigest(),)
        ).fetchone()
        if row:
            return row[0]
        if response is None:
            return None
        token = secrets.token_urlsafe(32)
        key = db.execute(
            "INSERT INTO guests(digest) VALUES (?)", (hashlib.sha256(token.encode()).hexdigest(),)
        ).lastrowid
        response.set_cookie(
            COOKIE,
            token,
            max_age=365 * 86400,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return key


def allowance(guest, account, reserve=False):
    now = time.time()
    with history_db(registry=True) as db:
        tables(db)
        db.execute("BEGIN IMMEDIATE")
        until = active_until(db, account)
        paid = until > now
        usage = db.execute(
            """SELECT g.created, g.pending, CASE WHEN g.account IS NULL OR g.account=? THEN t.title END
               FROM generations g LEFT JOIN generation_titles t ON t.id=g.id WHERE ((guest=? AND (account IS NULL OR ? IS NULL)) OR account=?)
                          AND created>? AND (pending=0 OR created>?) ORDER BY created DESC""",
            (account, guest, account, account, now - MONTH, now - 3600),
        ).fetchall()
        remaining = max(0, LIMIT - len(usage))
        if not reserve:
            return {
                "paid": paid,
                "until": until,
                "demoCheckout": demo_checkout(),
                "amount": PRICE,
                "remaining": remaining,
                "usage": [{"time": row[0], "title": row[2]} for row in usage if not row[1]],
                "purchaseUrl": os.getenv("STUDIO_PURCHASE_URL", ""),
            }
        if paid:
            return None
        if not remaining:
            raise HTTPException(
                403, "سهمیهٔ سه آگهی در ۳۰ روز تکمیل شده. برای ادامه اشتراک تهیه کن."
            )
        key = uuid4().hex
        db.execute("INSERT INTO generations VALUES (?,?,?,?,1)", (key, guest, account, now))
        return key


def finish(key, success, title=None):
    if key:
        with history_db(registry=True) as db:
            if success:
                db.execute("INSERT OR REPLACE INTO generation_titles VALUES (?,?)", (key, title))
                db.execute("UPDATE generations SET pending=0 WHERE id=?", (key,))
            else:
                db.execute("DELETE FROM generations WHERE id=?", (key,))


if __name__ == "__main__":
    from dotenv import load_dotenv

    from .history import ROOT

    load_dotenv(ROOT / ".env")

    parser = argparse.ArgumentParser(description="Activate 30 days after verifying payment")
    parser.add_argument("username")
    args = parser.parse_args()
    with history_db(registry=True) as db:
        tables(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id FROM accounts WHERE username=?", (args.username.lower(),)
        ).fetchone()
        if not row:
            parser.error("Unknown account")
        db.execute(
            """INSERT INTO subscriptions VALUES (?,?) ON CONFLICT(account)
                   DO UPDATE SET until=max(until, ?) + ?""",
            (row[0], time.time() + MONTH, time.time(), MONTH),
        )
    print("Subscription activated")
