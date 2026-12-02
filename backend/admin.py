"""Read-only account, subscription and quota reports."""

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


@router.get("/accounts")
def accounts(q: str = Query("", max_length=32), offset: int = Query(0, ge=0)):
    with history_db(registry=True) as db:
        prepare_avatars(db)
        rows = db.execute(
            """SELECT id, username,
                      EXISTS(SELECT 1 FROM account_avatars WHERE account_id=accounts.id)
               FROM accounts WHERE instr(lower(username), ?) > 0 OR ? = ''
               ORDER BY username, id LIMIT ? OFFSET ?""",
            (q.lower(), q, PAGE_SIZE + 1, offset),
        ).fetchall()
    return {
        "accounts": [
            {"id": account, "username": name, "hasAvatar": bool(has_avatar)}
            for account, name, has_avatar in rows[:PAGE_SIZE]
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
