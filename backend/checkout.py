"""Local demonstration of subscription checkout."""

import time
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request

from . import plans
from .auth import require_session
from .history import history_db


def buyer(request: Request):
    if not plans.demo_checkout(request.state.account):
        raise HTTPException(404)
    return request.state.account


router = APIRouter(prefix="/api/demo-orders", dependencies=[Depends(require_session)])


@router.post("")
def create(account: int = Depends(buyer)):
    order = uuid4().hex
    with history_db(registry=True) as db:
        plans.tables(db)
        db.execute(
            "INSERT INTO demo_orders VALUES (?,?,?,?,'pending',NULL)",
            (order, account, plans.PRICE, 30),
        )
    return {"id": order}


def receipt(db, order, account):
    row = db.execute(
        "SELECT amount, days, status, until FROM demo_orders WHERE id=? AND account=?",
        (order, account),
    ).fetchone()
    if not row:
        raise HTTPException(404, "سفارش پیدا نشد.")
    return dict(zip(("amount", "days", "status", "until"), row, strict=True))


@router.get("/{order}")
def get(order: str, account: int = Depends(buyer)):
    with history_db(registry=True) as db:
        return receipt(db, order, account)


@router.post("/{order}/{decision}")
def complete(order: str, decision: Literal["pay", "cancel", "fail"], account: int = Depends(buyer)):
    with history_db(registry=True) as db:
        db.execute("BEGIN IMMEDIATE")
        item = receipt(db, order, account)
        if item["status"] == "pending":
            until = None
            if decision == "pay":
                until = max(time.time(), plans.active_until(db, account)) + item["days"] * 86400
            db.execute(
                "UPDATE demo_orders SET status=?, until=? WHERE id=?",
                (
                    "paid" if until else "failed" if decision == "fail" else "cancelled",
                    until,
                    order,
                ),
            )
        return receipt(db, order, account)
