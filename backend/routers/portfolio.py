"""持仓路由 — 注册用户隔离的持仓 CRUD + 实时盈亏。需登录后访问。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from cache import ttl_cache
from config import TTL_REALTIME
from services import astock
from services import fund as fund_service
from services import portfolio as pf
from routers.auth import current_user

router = APIRouter(prefix="/api/portfolio", tags=["portfolio"])


class HoldingReq(BaseModel):
    code: str
    cost: float
    shares: float = 0
    source: Literal["existing", "today_buy"] = "existing"


class HoldingUpdateReq(BaseModel):
    cost: float
    shares: float = 0


class TradeReq(BaseModel):
    code: str
    side: str
    price: float
    shares: float
    trade_date: Optional[str] = None
    note: str = ""


def _trade_date(value: Optional[str]) -> str:
    if not value:
        return pf.business_date()
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="交易日期格式应为 YYYY-MM-DD") from exc


_MARKET_PULSE_SPECS = (
    ("sh000001", "000001", "上证指数"),
    ("sz399001", "399001", "深证成指"),
    ("sz399006", "399006", "创业板指"),
    ("sh000688", "000688", "科创50"),
)


@ttl_cache(TTL_REALTIME)
def _market_pulse_payload() -> dict:
    raw = astock.tencent_index_quote([symbol for symbol, _, _ in _MARKET_PULSE_SPECS])
    indices = []
    for _, code, fallback_name in _MARKET_PULSE_SPECS:
        item = raw.get(code)
        if not item:
            continue
        indices.append({
            "code": code,
            "name": item.get("name") or fallback_name,
            "price": item.get("price"),
            "change_amt": item.get("change_amt"),
            "change_pct": item.get("change_pct"),
        })
    return {"indices": indices}


@router.get("/market-pulse")
def market_pulse_route():
    """主要指数实时温度条（纯腾讯源，10s 缓存，公开只读）。"""
    return _market_pulse_payload()


@router.get("/search")
def unified_search(q: str = ""):
    """统一资产搜索：场内证券（A股/ETF/LOF）+ 场外公募基金。"""
    query = (q or "").strip()
    if not query:
        return {"results": []}

    with ThreadPoolExecutor(max_workers=2) as pool:
        inst_future = pool.submit(astock.search_instruments, query, 8)
        fund_future = pool.submit(fund_service.search_funds, query)
        inst_hits = inst_future.result() or []
        fund_hits = (fund_future.result() or [])[:8]

    exchange_rows: list[dict] = []
    exchange_types_by_code: dict[str, str] = {}
    for item in inst_hits:
        code = astock.normalize_code(item.get("code") or "")
        if len(code) != 6:
            continue
        typ = str(item.get("type") or "GP-A").upper()
        exchange_types_by_code[code] = typ
        if "ETF" in typ:
            badge = "ETF"
        elif typ == "LOF":
            badge = "LOF·场内"
        elif astock.is_fund_code(code):
            badge = "场内基金"
        else:
            badge = "A股"
        exchange_rows.append({
            "code": code,
            "name": item.get("name") or code,
            "asset_kind": "exchange",
            "badge": badge,
            "sub_label": str(item.get("pinyin") or "").upper(),
            "type": typ,
            "fund_type": "",
            "nav": None,
        })

    otc_rows: list[dict] = []
    seen_otc: set[str] = set()
    for f in fund_hits:
        code = astock.normalize_code(f.get("code") or "")
        if len(code) != 6 or code in seen_otc:
            continue
        ex_typ = exchange_types_by_code.get(code, "")
        if "ETF" in ex_typ:
            continue
        seen_otc.add(code)
        nav = f.get("nav")
        company = (f.get("company") or "").strip()
        sub_parts = [p for p in (company, f"净值 {nav}" if nav is not None else "") if p]
        otc_rows.append({
            "code": code,
            "name": f.get("name") or code,
            "asset_kind": "otc_fund",
            "badge": (f.get("fund_type") or "场外基金").strip(),
            "sub_label": " · ".join(sub_parts),
            "type": "OTC-FUND",
            "fund_type": (f.get("fund_type") or "").strip(),
            "nav": nav,
        })

    merged: list[dict] = []
    exact_code = astock.normalize_code(query) if query.isdigit() else ""
    if exact_code:
        merged.extend([r for r in exchange_rows if r["code"] == exact_code])
        merged.extend([r for r in otc_rows if r["code"] == exact_code])
        rest_ex = [r for r in exchange_rows if r["code"] != exact_code]
        rest_otc = [r for r in otc_rows if r["code"] != exact_code]
    else:
        rest_ex, rest_otc = exchange_rows, otc_rows

    i = j = 0
    while i < len(rest_ex) or j < len(rest_otc):
        if i < len(rest_ex):
            merged.append(rest_ex[i])
            i += 1
        if j < len(rest_otc):
            merged.append(rest_otc[j])
            j += 1

    return {"results": merged[:14]}


@router.get("/holdings")
def get_holdings(uid: int = Depends(current_user)):
    return {"holdings": pf.list_holdings(uid)}


@router.post("/holdings")
def add_holding(req: HoldingReq, uid: int = Depends(current_user)):
    code = astock.normalize_code(req.code)
    quote = astock.tencent_quote([code]).get(code, {})
    name = quote.get("name", "")
    today = pf.business_date()
    is_today_buy = req.source == "today_buy"
    hid = pf.add_holding(
        uid, code, req.cost, req.shares, name,
        pnl_start_date=today if is_today_buy else None,
        pnl_start_shares=req.shares if is_today_buy else 0,
        pnl_start_cash=req.cost * req.shares if is_today_buy else 0,
    )
    return {"ok": True, "id": hid}


@router.put("/holdings/{hid}")
def edit_holding(hid: int, req: HoldingUpdateReq, uid: int = Depends(current_user)):
    pf.update_holding(
        uid, hid, req.cost, req.shares,
        business_date=pf.business_date(),
    )
    return {"ok": True}


@router.delete("/holdings/{hid}")
def remove_holding(hid: int, uid: int = Depends(current_user)):
    pf.delete_holding(uid, hid)
    return {"ok": True}


@router.post("/trades")
def add_trade(req: TradeReq, uid: int = Depends(current_user)):
    code = astock.normalize_code(req.code)
    side = req.side.lower().strip()
    quote = astock.tencent_quote([code]).get(code, {})
    name = quote.get("name", "")
    try:
        result = pf.record_trade(uid, code=code, name=name, side=side,
                                 price=req.price, shares=req.shares,
                                 trade_date=_trade_date(req.trade_date),
                                 note=req.note.strip())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **result}


@router.get("/trades")
def get_trades(uid: int = Depends(current_user), code: Optional[str] = None,
               limit: int = Query(default=200, ge=1, le=1000)):
    normalized = astock.normalize_code(code) if code else None
    return {"trades": pf.list_trades(uid, normalized, limit)}


@router.get("/review/{code}")
def review(code: str, uid: int = Depends(current_user)):
    code = astock.normalize_code(code)
    return {"code": code, "kline": astock.baidu_kline_with_ma(code),
            "trades": pf.list_trades(uid, code, limit=500)}


@router.get("/quotes")
def quotes(uid: int = Depends(current_user)):
    """当前用户所有持仓的实时价格 + 盈亏汇总。"""
    holdings = pf.list_holdings(uid)
    if not holdings:
        return {"rows": [], "summary": {"market_value": 0, "cost_value": 0,
                                        "pnl": 0, "pnl_pct": 0,
                                        "today_pnl": 0, "today_pnl_pct": 0}}
    codes = list({h["code"] for h in holdings})
    q = astock.tencent_quote(codes)
    trade_stats = pf.trade_stats_by_code(uid)
    today = pf.business_date()
    today_trades = pf.trades_by_date(uid, today)
    rows = []
    total_mv = total_cost = 0.0
    total_today = total_today_base = 0.0
    total_realized = 0.0
    seen_codes: set[str] = set()
    for h in holdings:
        code = h["code"]
        first_for_code = code not in seen_codes
        seen_codes.add(code)
        info = q.get(code, {})
        stats = trade_stats.get(code, {}) if first_for_code else {}
        day = today_trades.get(code, {}) if first_for_code else {}
        price = info.get("price", 0) or 0
        last_close = info.get("last_close", 0) or 0
        shares = h["shares"] or 0
        cost = h["cost"] or 0
        mv = price * shares
        cost_val = cost * shares
        pnl = mv - cost_val
        pnl_pct = ((price / cost - 1) * 100) if cost else 0
        # 当日参考盈亏（对齐同花顺口径）：
        #   = 现价×当前持仓 + 当日卖出额 - 当日买入额 - 昨收×昨日持仓
        # 其中「昨日持仓」= 当前持仓 + 当日卖出股数 - 当日买入股数。
        # 这样清仓/减仓/加仓当天也能正确计入当日波动，而不是只看剩余股数。
        buy_sh, buy_cash = day.get("buy_shares", 0), day.get("buy_cash", 0)
        sell_sh, sell_cash = day.get("sell_shares", 0), day.get("sell_cash", 0)
        # 手工新增持仓只有明确选择“今日买入”时才作为当日现金流；created_at / updated_at
        # 只代表系统录入时间，不能推断实际成交日期。独立快照还能与当天后续交易叠加。
        if h.get("pnl_start_date") == today:
            buy_sh += h.get("pnl_start_shares", 0) or 0
            buy_cash += h.get("pnl_start_cash", 0) or 0
        prev_shares = shares + sell_sh - buy_sh          # 昨日收盘持仓
        prev_close_val = last_close * prev_shares          # 昨日收盘市值
        if last_close:
            today_pnl = price * shares + sell_cash - buy_cash - prev_close_val
        else:
            today_pnl = 0
        # 当日盈亏比基数：昨收市值 + 当日买入成本（当日新建仓也有合理分母）
        today_base = prev_close_val + buy_cash
        realized = (stats.get("realized_pnl", 0) or 0) if first_for_code else 0.0
        total_mv += mv
        total_cost += cost_val
        total_today += today_pnl
        total_realized += realized
        total_today_base += today_base
        rows.append({
            "id": h["id"], "code": h["code"],
            "name": info.get("name") or h.get("name") or h["code"],
            "price": price, "last_close": last_close,
            "change_pct": info.get("change_pct", 0),
            "cost": cost, "shares": shares,
            "today_buy_shares": h.get("today_buy_shares", 0),
            "sellable_shares": h.get("sellable_shares", shares),
            "locked_shares": h.get("locked_shares", 0),
            "t1_locked": bool(h.get("t1_locked")),
            "market_value": round(mv, 2), "cost_value": round(cost_val, 2),
            "pnl": round(pnl, 2), "pnl_pct": round(pnl_pct, 2),
            "today_pnl": round(today_pnl, 2),
            "trade_count": stats.get("trade_count", 0),
            "realized_pnl": round(realized, 2),
            "last_trade_date": stats.get("last_trade_date", ""),
            "last_trade_side": stats.get("last_trade_side", ""),
        })
    total_pnl = total_mv - total_cost
    summary = {
        "market_value": round(total_mv, 2), "cost_value": round(total_cost, 2),
        "pnl": round(total_pnl, 2),
        "pnl_pct": round((total_pnl / total_cost * 100) if total_cost else 0, 2),
        "today_pnl": round(total_today, 2),
        "today_pnl_pct": round((total_today / total_today_base * 100)
                               if total_today_base else 0, 2),
        "realized_pnl": round(total_realized, 2),
    }
    return {"rows": rows, "summary": summary}
