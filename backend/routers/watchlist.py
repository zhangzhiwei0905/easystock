"""明日关注路由 — 复用自定义分组的保留分组机制，加一层 DeepSeek 深度分析。"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from services import astock
from services import groups as gp
from services import watch_analysis as wa
from services.deepseek import DeepSeekError, tomorrow_watch_summary
from routers.auth import current_user

router = APIRouter(prefix="/api/watchlist", tags=["watchlist"])


def _support_resistance(kline: dict, window: int = 20) -> dict:
    """近 N 个交易日最低价 → 支撑位，最高价 → 压力位。简单、透明、不引入额外指标库。"""
    highs, lows = [], []
    for r in (kline.get("rows") or [])[-window:]:
        try:
            highs.append(float(r.get("high")))
            lows.append(float(r.get("low")))
        except (TypeError, ValueError):
            continue
    if not highs or not lows:
        return {}
    return {"support": min(lows), "resistance": max(highs), "window": len(highs)}


def _kline_trend(kline: dict) -> dict:
    """近 5/20/60 个交易日涨跌幅（与 routers/sector.py 的同名 helper 逻辑一致）。"""
    closes = []
    for r in kline.get("rows") or []:
        try:
            closes.append(float(r.get("close")))
        except (TypeError, ValueError):
            continue
    if len(closes) < 2:
        return {}
    cur = closes[-1]

    def chg(n: int):
        if len(closes) > n and closes[-1 - n]:
            return round((cur / closes[-1 - n] - 1) * 100, 2)
        return None

    return {"chg_5d": chg(5), "chg_20d": chg(20), "chg_60d": chg(60)}


def _pankou(side: list, label: str) -> str:
    parts = [f"{label}{i + 1} {x['price']}×{int(x['vol'])}手"
             for i, x in enumerate(side) if x.get("price")]
    return " | ".join(parts) or "（无）"


def _build_facts(quote: dict, kline: dict, sr: dict, trend: dict) -> str:
    ma_row = (kline.get("rows") or [{}])[-1]
    return (
        f"现价={quote.get('price')} 昨收={quote.get('last_close')} "
        f"涨跌幅={quote.get('change_pct')}% 成交额={quote.get('amount_wan')}万 "
        f"换手率={quote.get('turnover_pct')}% 量比={quote.get('vol_ratio')}\n"
        f"MA5={ma_row.get('ma5avgprice')} MA10={ma_row.get('ma10avgprice')} "
        f"MA20={ma_row.get('ma20avgprice')}\n"
        f"近20日支撑位={sr.get('support')} 压力位={sr.get('resistance')}\n"
        f"近期涨跌幅：5日={trend.get('chg_5d')}% / 20日={trend.get('chg_20d')}% "
        f"/ 60日={trend.get('chg_60d')}%\n"
        f"五档买盘：{_pankou(quote.get('bids', []), '买')}\n"
        f"五档卖盘：{_pankou(quote.get('asks', []), '卖')}"
    )


def _analyze_one(uid: int, code: str) -> dict:
    quote = astock.tencent_quote([code]).get(code, {})
    if not quote or not quote.get("price"):
        return {"ok": False, "code": code, "error": f"未获取到行情数据：{code}"}
    kline = astock.stock_kline_with_ma(code)
    sr = _support_resistance(kline)
    trend = _kline_trend(kline)
    facts = _build_facts(quote, kline, sr, trend)
    name = quote.get("name") or code
    try:
        analysis = tomorrow_watch_summary(name, code, facts)
    except DeepSeekError as e:
        return {"ok": False, "code": code, "error": str(e)}
    wa.save_analysis(uid, code, facts, analysis)
    return {"ok": True, "code": code, "analysis": analysis}


@router.get("")
def watchlist_route(uid: int = Depends(current_user)):
    gid = gp.ensure_reserved_group(uid)
    stocks = gp.list_stocks(uid, gid)
    if not stocks:
        return {"rows": []}
    codes = [s["code"] for s in stocks]
    q = astock.tencent_quote(codes)
    saved = wa.get_all_for_user(uid)
    rows = []
    for s in stocks:
        info = q.get(s["code"], {})
        a = saved.get(s["code"])
        rows.append({
            "code": s["code"],
            "name": info.get("name") or s.get("name") or s["code"],
            "price": info.get("price", 0) or 0,
            "last_close": info.get("last_close", 0) or 0,
            "change_pct": info.get("change_pct", 0) or 0,
            "analysis": a["analysis"] if a else None,
            "generated_at": a["generated_at"] if a else None,
        })
    return {"rows": rows}


@router.post("/{code}/analyze")
def analyze_route(code: str, uid: int = Depends(current_user)):
    code = astock.normalize_code(code)
    return _analyze_one(uid, code)


@router.post("/analyze-all")
def analyze_all_route(uid: int = Depends(current_user)):
    gid = gp.ensure_reserved_group(uid)
    stocks = gp.list_stocks(uid, gid)
    success, failed = [], []
    for s in stocks:
        result = _analyze_one(uid, s["code"])
        if result["ok"]:
            success.append(result["code"])
        else:
            failed.append({"code": result["code"], "error": result["error"]})
    return {"success": success, "failed": failed}
