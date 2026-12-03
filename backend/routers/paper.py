"""模拟操盘只读看板与账户重置接口。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from config import alerts_monitor_enabled
from routers.auth import current_user
from services import astock
from services import paper_trading as paper

router = APIRouter(prefix="/api/paper", tags=["paper"])

SHANGHAI = ZoneInfo("Asia/Shanghai")


class ResetReq(BaseModel):
    confirm: bool = False


class AckReq(BaseModel):
    up_to_id: Optional[int] = None


def _parse_date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD") from exc


def _quotes(user_id: int) -> dict:
    codes = paper.position_codes(user_id)
    return astock.tencent_quote(codes) if codes else {}


def _overview(user_id: int) -> dict:
    now = datetime.now(SHANGHAI)
    account = paper.ensure_account(user_id, now=now)
    quotes = _quotes(user_id)
    summary = paper.summary(user_id, quotes=quotes, now=now)
    positions = paper.list_positions(user_id, quotes=quotes, now=now)
    paper.capture_all_snapshots(
        paper.business_date(now), quotes, now=now)
    return {
        "account": account,
        "summary": summary,
        "positions": positions,
        "trades": paper.list_trades(user_id, limit=200),
        "decisions": paper.list_decisions(user_id, limit=100),
        "equity": paper.equity_history(user_id),
        "strategy": paper.strategy(),
        "monitor_enabled": alerts_monitor_enabled(),
        "as_of": now.isoformat(timespec="seconds"),
    }


@router.get("")
def overview(uid: int = Depends(current_user)):
    return _overview(uid)


@router.get("/summary")
def summary(uid: int = Depends(current_user)):
    now = datetime.now(SHANGHAI)
    quotes = _quotes(uid)
    data = paper.summary(uid, quotes=quotes, now=now)
    paper.capture_all_snapshots(
        paper.business_date(now), quotes, now=now)
    return {"summary": data, "strategy": paper.strategy()}


@router.get("/positions")
def positions(uid: int = Depends(current_user)):
    return {"positions": paper.list_positions(uid, quotes=_quotes(uid))}


@router.get("/trades")
def trades(
    uid: int = Depends(current_user),
    code: Optional[str] = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    normalized = astock.normalize_code(code) if code else None
    return {"trades": paper.list_trades(
        uid, code=normalized, limit=limit, offset=offset)}


@router.get("/decisions")
def decisions(
    uid: int = Depends(current_user),
    code: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    normalized = astock.normalize_code(code) if code else None
    return {"decisions": paper.list_decisions(
        uid, code=normalized, limit=limit, offset=offset)}


@router.get("/equity")
def equity(uid: int = Depends(current_user)):
    return {"equity": paper.equity_history(uid)}


@router.get("/strategy")
def strategy():
    return paper.strategy()


@router.get("/notifications")
def notifications(
    date: Optional[str] = None,
    uid: int = Depends(current_user),
):
    return paper.get_notifications(uid, trade_date=_parse_date(date))


@router.post("/notifications/ack")
def ack_notifications(
    req: Optional[AckReq] = None,
    uid: int = Depends(current_user),
):
    payload = paper.ack_notifications(
        uid,
        up_to_id=req.up_to_id if req else None,
    )
    return {"ok": True, **payload}


@router.post("/reset")
def reset(req: ResetReq, uid: int = Depends(current_user)):
    if not req.confirm:
        raise HTTPException(status_code=400, detail="重置会清空模拟流水，请确认后操作")
    return {
        "ok": True,
        "account": paper.reset_account(uid),
    }
