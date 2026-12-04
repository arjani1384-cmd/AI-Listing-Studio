"""Read-only account, subscription and quota reports."""

import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from . import plans
from .auth import avatar_response, is_admin, prepare_avatars, require_session
from .history import history_db

PAGE_SIZE = 25


async def require_admin(request: Request, response: Response):
    if not is_admin(request.state.account):
        raise HTTPException(403, "دسترسی به پنل مدیریت مجاز نیست.")
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/admin", dependencies=[Depends(require_session), Depends(require_admin)]
)


ACCOUNT_STATUS = """
WITH usage AS (
    SELECT account, kind FROM generations
    WHERE created > :window AND (pending = 0 OR created > :reservation)
    GROUP BY account, kind HAVING count(*) >= :limit
), demo AS (
    SELECT account, max(until) AS until FROM demo_orders
    WHERE :demo AND status = 'paid' GROUP BY account
), account_plans AS (
    SELECT a.id, a.username, max(coalesce(s.until, 0), coalesce(d.until, 0)) AS until
    FROM accounts a LEFT JOIN subscriptions s ON s.account = a.id
                    LEFT JOIN demo d ON d.account = a.id
), account_status AS (
    SELECT *, until > :now AS active,
           until > :now AND until <= :soon AS expiring,
           until <= :now AND EXISTS(SELECT 1 FROM usage WHERE usage.account = account_plans.id)
               AS exhausted
    FROM account_plans
)
"""


@router.get("/accounts")
def accounts(
    q: str = Query("", max_length=32),
    offset: int = Query(0, ge=0),
    status: Literal["all", "free", "active", "expiring", "exhausted"] = "all",
):
    now = time.time()
    params = {
        "now": now,
        "soon": now + 7 * 86400,
        "window": now - plans.MONTH,
        "reservation": now - plans.RESERVATION_TIMEOUT,
        "limit": plans.LIMIT,
        "demo": plans.demo_checkout(),
        "q": q.lower(),
        "offset": offset,
        "page": PAGE_SIZE + 1,
        "status": status,
    }
    with history_db(registry=True) as db:
        prepare_avatars(db)
        plans.tables(db)
        db.execute("BEGIN")
        counts = db.execute(
            ACCOUNT_STATUS
            + """
            SELECT count(*), coalesce(sum(active), 0), coalesce(sum(expiring), 0),
                   coalesce(sum(exhausted), 0) FROM account_status
            """,
            params,
        ).fetchone()
        rows = db.execute(
            ACCOUNT_STATUS
            + """
            SELECT id, username, active, expiring,
                   EXISTS(SELECT 1 FROM account_avatars WHERE account_id = account_status.id)
            FROM account_status
            WHERE (:q = '' OR instr(lower(username), :q) > 0)
              AND CASE :status
                  WHEN 'free' THEN NOT active
                  WHEN 'active' THEN active
                  WHEN 'expiring' THEN expiring
                  WHEN 'exhausted' THEN exhausted
                  ELSE 1
              END
            ORDER BY username, id LIMIT :page OFFSET :offset
            """,
            params,
        ).fetchall()
    return {
        "overview": dict(zip(("all", "active", "expiring", "exhausted"), counts, strict=True)),
        "accounts": [
            {
                "id": account,
                "username": name,
                "hasAvatar": bool(has_avatar),
                "status": "expiring" if expiring else "active" if active else "free",
            }
            for account, name, active, expiring, has_avatar in rows[:PAGE_SIZE]
        ],
        "nextOffset": offset + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
    }


@router.get("/accounts/{account}/avatar")
def account_avatar(account: int):
    return avatar_response(account)


@router.get("/accounts/{account}")
def account_report(account: int, offset: int = Query(0, ge=0)):
    with history_db(registry=True) as db:
        plans.tables(db)
        prepare_avatars(db)
        row = db.execute(
            """SELECT username, EXISTS(SELECT 1 FROM account_avatars WHERE account_id=accounts.id)
               FROM accounts WHERE id=?""",
            (account,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "حساب پیدا نشد.")
        orders = db.execute(
            """SELECT id, amount, status, until FROM demo_orders WHERE account=?
               ORDER BY rowid DESC LIMIT ? OFFSET ?""",
            (account, PAGE_SIZE + 1, offset),
        ).fetchall()
    plan = plans.allowance(account)
    return {
        "username": row[0],
        "hasAvatar": bool(row[1]),
        "paid": plan["paid"],
        "until": plan["until"],
        "quotas": plan["quotas"],
        "orders": [
            {"id": key, "amount": amount, "status": status, "until": until, "type": "demo"}
            for key, amount, status, until in orders[:PAGE_SIZE]
        ],
        "nextOffset": offset + PAGE_SIZE if len(orders) > PAGE_SIZE else None,
    }


@router.get("/orders")
def recent_orders(
    status: Literal["all", "pending", "paid", "cancelled"] = "all",
    offset: int = Query(0, ge=0),
):
    with history_db(registry=True) as db:
        plans.tables(db)
        rows = db.execute(
            """SELECT o.id, a.id, a.username, o.amount, o.status
               FROM demo_orders o JOIN accounts a ON a.id=o.account
               WHERE ? = 'all' OR o.status = ?
               ORDER BY o.rowid DESC LIMIT ? OFFSET ?""",
            (status, status, PAGE_SIZE + 1, offset),
        ).fetchall()
    return {
        "orders": [
            {
                "id": order,
                "accountId": account,
                "username": username,
                "amount": amount,
                "status": state,
                "type": "demo",
            }
            for order, account, username, amount, state in rows[:PAGE_SIZE]
        ],
        "nextOffset": offset + PAGE_SIZE if len(rows) > PAGE_SIZE else None,
    }
