"""Account quotas, subscriptions and legacy guest lookup."""

import argparse
import hashlib
import os
import time
from uuid import uuid4

from fastapi import HTTPException

from .history import history_db

MONTH = 30 * 86400
LIMIT = 3
RESERVATION_TIMEOUT = 3600
QUOTA_ERRORS = {
    "listing": "سهمیهٔ سه آگهی در ۳۰ روز تکمیل شده. برای ادامه اشتراک تهیه کن.",
    "studio": "سهمیهٔ سه تصویر استودیویی در ۳۰ روز تکمیل شده. برای ادامه اشتراک تهیه کن.",
}
COOKIE = "studio_guest"


PRICE = 99000


def demo_checkout(account=None):
    mode = os.getenv("STUDIO_DEMO_CHECKOUT")
    if mode == "1":
        return True  # Existing isolated demonstration mode.
    if mode == "admin" and account is not None:
        from .auth import is_admin

        return is_admin(account)
    return False


def active_until(db, account):
    row = db.execute("SELECT until FROM subscriptions WHERE account=?", (account,)).fetchone()
    until = row[0] if row else 0
    if demo_checkout(account):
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
               (id TEXT PRIMARY KEY, guest INTEGER, account INTEGER, created REAL, pending INTEGER,
                kind TEXT NOT NULL DEFAULT 'listing')""")
    if not has_generation_kind(db):
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not has_generation_kind(db):
                db.execute(
                    "ALTER TABLE generations ADD COLUMN kind TEXT NOT NULL DEFAULT 'listing'"
                )
    db.execute("CREATE TABLE IF NOT EXISTS generation_titles (id TEXT PRIMARY KEY, title TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS subscriptions (account INTEGER PRIMARY KEY, until REAL)")


def has_generation_kind(db):
    return any(column[1] == "kind" for column in db.execute("PRAGMA table_info(generations)"))


def guest_id(request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with history_db(registry=True) as db:
        tables(db)
        row = db.execute(
            "SELECT id FROM guests WHERE digest=?", (hashlib.sha256(token.encode()).hexdigest(),)
        ).fetchone()
        return row[0] if row else None


def generation_usage(db, account, now):
    return db.execute(
        """SELECT g.kind, g.created, g.pending, t.title
           FROM generations g LEFT JOIN generation_titles t ON t.id=g.id
           WHERE g.account=? AND created>? AND (pending=0 OR created>?)
           ORDER BY created DESC""",
        (account, now - MONTH, now - RESERVATION_TIMEOUT),
    ).fetchall()


def allowance(account):
    with history_db(registry=True) as db:
        tables(db)
        db.execute("BEGIN")
        now = time.time()
        until = active_until(db, account)
        usage = generation_usage(db, account, now)
        quotas = {}
        for kind in QUOTA_ERRORS:
            entries = [row for row in usage if row[0] == kind]
            quotas[kind] = {
                "limit": LIMIT,
                "remaining": max(0, LIMIT - len(entries)),
                "usage": [
                    {"time": created, "title": title}
                    for _, created, pending, title in entries
                    if not pending
                ],
            }
        return {
            "paid": until > now,
            "until": until,
            "demoCheckout": demo_checkout(account),
            "amount": PRICE,
            "quotas": quotas,
            "purchaseUrl": os.getenv("STUDIO_PURCHASE_URL", ""),
        }


def reserve(account, kind):
    with history_db(registry=True) as db:
        tables(db)
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        if active_until(db, account) > now:
            return None
        usage = generation_usage(db, account, now)
        if sum(row[0] == kind for row in usage) >= LIMIT:
            raise HTTPException(403, QUOTA_ERRORS[kind])
        key = uuid4().hex
        db.execute(
            "INSERT INTO generations (id, account, created, pending, kind) VALUES (?,?,?,1,?)",
            (key, account, now, kind),
        )
        return key


def finish(key, success, title=None):
    if key is None:
        return
    with history_db(registry=True) as db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        if success:
            completed = db.execute(
                """UPDATE generations SET pending=0, created=?
                   WHERE id=? AND pending=1 AND created>? RETURNING account, kind""",
                (now, key, now - RESERVATION_TIMEOUT),
            ).fetchone()
            if completed:
                if title is not None:
                    db.execute("INSERT INTO generation_titles VALUES (?,?)", (key, title))
                account, kind = completed
                usage = generation_usage(db, account, now)
                # Alert on the last completed generation, regardless of reservation order.
                completed_count = sum(row[0] == kind and not row[2] for row in usage)
                if completed_count == LIMIT and active_until(db, account) <= now:
                    return max(0, LIMIT - sum(row[0] != kind for row in usage))
                return None
        db.execute("DELETE FROM generations WHERE id=? AND pending=1", (key,))
    if success:
        raise HTTPException(503, "زمان پردازش تمام شد. دوباره تلاش کن.")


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
