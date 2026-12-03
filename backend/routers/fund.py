"""基金路由 — 自选基金 CRUD + 实时估值 + 今日收益汇总 + 基金详情。

展示组装（今日收益口径、无估值基金的加权估算、汇总聚合）全部在本层；
services/fund.py 保持扁平原始结构（spec/backend/quality-guidelines.md）。

今日收益口径（PRD D1，MVP 近似）：今日收益 = 买入金额 × 估值涨跌幅%。
无盘中估值的主动型基金（GSZZL=null）：
  - 重仓股缓存已热（用户开过详情页）→ Σ(占净值比% × 个股实时涨跌幅%)/100
    加权估算，标 estimated=true；
  - 缓存未命中 → change_pct/today_pnl 置 null 并标 need_warmup，前端显示
    「暂无盘中估值」。冷启动不在轮询路径补抓，防止放大 em_get 节流占用
    （design.md 取舍 3）。

QDII 基金（纳指/标普/道琼斯等）无盘中官方估值，重仓是美股：重仓股缓存
已热且季报未过期（_holdings_fresh，过期旧权重的估算不如指数参考）时走
同一条重仓加权估算（mixed_quote 混取 A 股 + 美股实时行情，标
estimated=true，进 estimated_pnl 估算口径汇总，数值反映最近一晚美股
收盘）；否则按名称匹配挂隔夜美股指数涨跌作 ref_index 参考（仅展示、
不进任何汇总）。QDII 当日净值反映的是前一晚美股收盘。
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from services import astock
from services import fund as fund_service
from routers.auth import current_user

router = APIRouter(prefix="/api/fund", tags=["fund"])

NAV_HISTORY_DAYS = 30

# 季报重仓超过 ~4 个报告期视为过期：旧权重的加权估算可能还不如指数参考
# 可靠（实测华安纳指 040046 的 F10 最新季报停在 2022Q4）。
STALE_REPORT_SECONDS = 550 * 86400


class FundAddReq(BaseModel):
    code: str
    name: str = ""
    amount: float = Field(default=0, ge=0)


class FundAmountReq(BaseModel):
    amount: float = Field(ge=0)


def _weighted_change_pct(stocks: list[dict], quotes: dict) -> float | None:
    """Σ(占净值比% × 实时涨跌幅%) / 100。取不到任何行情时返回 None。"""
    total = 0.0
    hit = False
    for s in stocks:
        if not s.get("quoteable", True):
            continue
        quote = quotes.get(s["code"]) or {}
        change = quote.get("change_pct")
        ratio = s.get("ratio") or 0
        if change is None or not ratio:
            continue
        total += ratio * change / 100
        hit = True
    return round(total, 2) if hit else None


# 名称关键词 → 腾讯美股指数符号。命中且官方估值/重仓估算都拿不到时，
# 前端展示「隔夜{指数名} ±x.xx%」参考。
_OVERNIGHT_INDEX_RULES = [
    ("纳斯达克", "usNDX"),
    ("纳指", "usNDX"),
    ("标普", "usINX"),
    ("道琼斯", "usDJI"),
]


def _overnight_symbol(name: str) -> str | None:
    for kw, symbol in _OVERNIGHT_INDEX_RULES:
        if kw in (name or ""):
            return symbol
    return None


def _holdings_fresh(hold: dict) -> bool:
    """重仓股报告期是否够新；日期缺失/解析失败按过期处理。"""
    try:
        reported = time.mktime(time.strptime(hold.get("report_date") or "",
                                             "%Y-%m-%d"))
    except ValueError:
        return False
    return time.time() - reported < STALE_REPORT_SECONDS


@router.get("/search")
def search_funds(key: str = Query(min_length=1), uid: int = Depends(current_user)):
    return {"results": fund_service.search_funds(key)}


@router.post("/list")
def add_fund(req: FundAddReq, uid: int = Depends(current_user)):
    code = astock.normalize_code(req.code)
    if len(code) != 6:
        raise HTTPException(status_code=400, detail="基金代码格式不正确")
    if fund_service.get_fund_holding(uid, code):
        raise HTTPException(status_code=400, detail="该基金已在自选中")
    name = (req.name or "").strip()
    if not name:
        # 名称兜底：估值接口回查 SHORTNAME（顺带把该代码拉进估值缓存）
        name = (fund_service.fund_valuations([code]).get(code) or {}).get("name") or ""
    fid = fund_service.add_fund_holding(uid, code, name, req.amount)
    return {"ok": True, "id": fid, "code": code, "name": name}


@router.put("/list/{fid}")
def update_fund(fid: int, req: FundAmountReq, uid: int = Depends(current_user)):
    fund_service.update_fund_amount(uid, fid, req.amount)
    return {"ok": True}


@router.delete("/list/{fid}")
def remove_fund(fid: int, uid: int = Depends(current_user)):
    fund_service.remove_fund_holding(uid, fid)
    return {"ok": True}


@router.get("/list")
def list_funds(uid: int = Depends(current_user)):
    """自选 + 实时估值 + 今日收益 + 汇总。前端 60s 轮询端点。

    节流预算：估值批量接口在 service 层 TTL 30s（< 轮询间隔 60s），每轮
    最多 1 次 em_get；重仓股只在缓存已热时读取（cached_stock_holdings），
    不触发上游。路由本身不整包缓存——买入金额是用户数据，编辑后必须立即可见。
    """
    holdings = fund_service.list_fund_holdings(uid)
    if not holdings:
        return {"rows": [], "summary": {
            "today_pnl": 0, "estimated_pnl": 0, "count": 0,
            "valued_count": 0, "estimate_time": None}}

    codes = sorted({h["code"] for h in holdings})
    valuations = fund_service.fund_valuations(codes)

    # 无盘中估值的基金：只读重仓股缓存，合并去重后一次腾讯批量行情
    # （A股 + 美股混排，mixed_quote 分流）
    cached_holdings: dict[str, dict] = {}
    stock_codes: set[str] = set()
    for h in holdings:
        val = valuations.get(h["code"]) or {}
        if val.get("gszzl") is not None:
            continue
        hold = fund_service.cached_stock_holdings(h["code"])
        if hold:
            cached_holdings[h["code"]] = hold
            stock_codes.update(
                s["code"] for s in hold["stocks"] if s.get("quoteable", True)
            )
    quotes = astock.mixed_quote(sorted(stock_codes)) if stock_codes else {}

    rows = []
    total_pnl = 0.0
    total_estimated_pnl = 0.0
    valued_count = 0
    estimate_time = None
    for h in holdings:
        val = valuations.get(h["code"]) or {}
        amount = h["amount"] or 0
        gszzl = val.get("gszzl")
        estimated = False
        need_warmup = False
        if gszzl is not None:
            change_pct = gszzl
            valued_count += 1
            if val.get("gztime") and (estimate_time is None or val["gztime"] > estimate_time):
                estimate_time = val["gztime"]
        else:
            hold = cached_holdings.get(h["code"])
            if hold and _holdings_fresh(hold):
                change_pct = _weighted_change_pct(hold["stocks"], quotes)
                estimated = change_pct is not None
            else:
                change_pct = None
                need_warmup = True
        today_pnl = (round(amount * change_pct / 100, 2)
                     if change_pct is not None and amount > 0 else None)
        if today_pnl is not None:
            if estimated:
                total_estimated_pnl += today_pnl
            else:
                total_pnl += today_pnl
        rows.append({
            "id": h["id"], "code": h["code"],
            "name": val.get("name") or h.get("name") or h["code"],
            "amount": amount,
            "gsz": val.get("gsz"), "gszzl": gszzl,
            "gztime": val.get("gztime"), "nav": val.get("nav"),
            "pdate": val.get("pdate"),
            "change_pct": change_pct,
            "estimated": estimated,
            "need_warmup": need_warmup,
            "today_pnl": today_pnl,
            "ref_index": None,
        })

    # 无任何估值的 QDII（纳指等）：一次批量拉隔夜指数，挂 ref_index 参考。
    # 有官方估值或重仓估算的行不挂，官方口径优先。
    ref_rows: dict[str, list[dict]] = {}
    for r in rows:
        if r["change_pct"] is not None:
            continue
        symbol = _overnight_symbol(r["name"])
        if symbol:
            ref_rows.setdefault(symbol, []).append(r)
    index_quotes = (astock.tencent_us_index(sorted(ref_rows))
                    if ref_rows else {})
    for symbol, hit_rows in ref_rows.items():
        q = index_quotes.get(symbol.lower()) or {}
        if not q:
            continue
        for r in hit_rows:
            r["ref_index"] = {
                "symbol": symbol, "name": q.get("name") or symbol,
                "change_pct": q.get("change_pct"),
                "quote_time": q.get("quote_time") or "",
            }

    summary = {
        "today_pnl": round(total_pnl, 2),          # 官方估值口径
        "estimated_pnl": round(total_estimated_pnl, 2),  # 重仓股加权估算口径
        "count": len(rows),
        "valued_count": valued_count,
        "estimate_time": estimate_time,
    }
    return {"rows": rows, "summary": summary}


@router.get("/detail/{code}")
def fund_detail(code: str, uid: int = Depends(current_user)):
    """基金详情：重仓股实时表现（含加权贡献）+ 资产配置 + 近 30 日净值。

    一次性打开端点：jjcc / pingzhongdata / lsjz 各 1 次 em_get（冷启动
    ~7.5s），TTL 12h 不构成持续压力；打开即预热重仓股缓存，供 /list 的
    无估值基金估算使用。
    """
    code = astock.normalize_code(code)
    if len(code) != 6:
        raise HTTPException(status_code=400, detail="基金代码格式不正确")

    valuation = fund_service.fund_valuations([code]).get(code) or None
    name = (valuation or {}).get("name") or ""

    holdings_data = fund_service.fund_stock_holdings(code)
    holdings = None
    if holdings_data:
        stocks = holdings_data.get("stocks") or []
        quote_codes = [s["code"] for s in stocks if s.get("quoteable", True)]
        quotes = astock.mixed_quote(quote_codes) if quote_codes else {}
        rows = []
        weighted = 0.0
        any_quote = False
        for s in stocks:
            quote = quotes.get(s["code"]) or {}
            change = quote.get("change_pct") if s.get("quoteable", True) else None
            ratio = s.get("ratio") or 0
            contribution = None
            if change is not None:
                contribution = round(ratio * change / 100, 4)
                weighted += ratio * change / 100
                any_quote = True
            rows.append({
                **s,
                "price": quote.get("price") if quote else None,
                "change_pct": change,
                "contribution": contribution,   # 该股对基金净值的拉动（百分点）
            })
        holdings = {
            "report_date": holdings_data.get("report_date") or "",
            "report_label": holdings_data.get("report_label") or "",
            "stocks": rows,
            "weighted_change_pct": round(weighted, 2) if any_quote else None,
            "total_ratio": round(sum(s.get("ratio") or 0 for s in stocks), 2),
        }

    return {
        "code": code,
        "name": name,
        "valuation": valuation,
        "holdings": holdings,
        "asset_allocation": fund_service.fund_asset_allocation(code) or None,
        "nav_history": fund_service.fund_nav_history(code, days=NAV_HISTORY_DAYS),
    }
