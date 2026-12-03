"""个股综合分析路由 — 每个 Tab 一个端点，前端懒加载。"""
from __future__ import annotations

import gzip
import json
import threading
import time
from typing import Optional

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from fastapi import APIRouter

from cache import ttl_cache
from config import REPORTS_DIR, TTL_INTRADAY, TTL_REALTIME, TTL_SLOW
from services import astock
from services import fund as fund_service
from services.deepseek import DeepSeekError, fund_summary, stock_summary

router = APIRouter(prefix="/api/stock", tags=["stock"])

_profile_cache: dict[str, tuple[float, dict]] = {}
_profile_cache_lock = threading.Lock()


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ── 搜索（代码 / 拼音首字母 / 中文名）────────────────────────────────────
@router.get("/search")
def search(q: str = ""):
    # 腾讯 smartbox 统一返回 A 股 + ETF/LOF；本地 A 股名录兜底。
    return {"results": astock.search_instruments(q, limit=10)}


@router.get("/names")
def names():
    return {
        "stocks": [
            {"code": s["code"], "name": s["name"]}
            for s in astock.stock_directory()
            if s.get("code") and s.get("name")
        ]
    }


# ── 概览 ──────────────────────────────────────────────────────────────
@ttl_cache(TTL_REALTIME)
def _quote_payload(code: str) -> dict:
    return {"code": code, "quote": astock.tencent_quote([code]).get(code, {})}


@ttl_cache(TTL_INTRADAY)
def _kline_payload(code: str) -> dict:
    return {"code": code, "kline": astock.stock_kline_with_ma(code)}


def _profile_payload(code: str) -> dict:
    """Cache only successful Eastmoney profiles and retain the last good value."""
    now = time.time()
    with _profile_cache_lock:
        hit = _profile_cache.get(code)
        if hit and (now - hit[0]) < TTL_SLOW:
            return {"code": code, "info": hit[1]}

    info = astock.eastmoney_stock_info(code)
    if info:
        with _profile_cache_lock:
            _profile_cache[code] = (now, info)
        return {"code": code, "info": info}

    # Eastmoney may transiently return an empty payload. Do not replace a
    # previously successful profile or cache a first-load failure for an hour.
    return {"code": code, "info": hit[1] if hit else {}}


@router.get("/{code}/quote")
def quote(code: str):
    return _quote_payload(astock.normalize_code(code))


@router.get("/{code}/kline")
def kline(code: str):
    return _kline_payload(astock.normalize_code(code))


@ttl_cache(TTL_REALTIME)
def _intraday_payload(code: str) -> dict:
    # 当日分时给盯盘用，10s 刷新；腾讯上游是分钟级轻量接口，这个频率无压力。
    return astock.tencent_intraday_detail(code)


def _intraday_archive(code: str, date: str) -> dict:
    """读本地永久存档（gzip 优先，兼容未压缩）；无该股返回空。"""
    base = REPORTS_DIR / "intraday" / date
    try:
        gz = base.with_suffix(".json.gz")
        if gz.is_file():
            data = json.loads(gzip.decompress(gz.read_bytes()).decode("utf-8"))
        else:
            data = json.loads(base.with_suffix(".json").read_text(encoding="utf-8"))
        rec = data.get(code) or {}
        if rec.get("points"):
            return {"date": date, "prev_close": rec.get("prev_close") or 0.0,
                    "points": rec["points"]}
    except Exception:
        pass
    return {}


def _intraday_history_payload(code: str, date: str) -> dict:
    """历史分时：本地永久存档（生成日固化、毫秒级）→ 东财 trends2（5 日窗口兜底）。

    存档由日报生成流程落盘（附录 D），是历史日报抽屉分时的首选来源；
    东财仅在存档缺失（如存档机制上线前的日期且仍在 5 日窗口内）时兜底。
    """
    out = _intraday_archive(code, date)
    if out:
        return out
    out = astock.eastmoney_intraday_history(code, date)
    if not out:
        return {}
    # 东财命中：昨收基准由快照涨跌幅反推（画基准线用，精度足够）
    info = _quote_payload(code).get("quote") or {}
    base = info.get("price") or 0.0
    chg = info.get("change_pct") or 0.0
    if chg:
        out["prev_close"] = round(base / (1 + chg / 100), 3)
    return out


@router.get("/{code}/intraday")
def intraday(code: str, date: Optional[str] = None):
    """当日分时明细（价格/分钟量/分时均价/昨收）；带 date 返回该日历史分时
    （东财 5 日窗口，窗口外回退本地永久存档）。"""
    code = astock.normalize_code(code)
    if date and date != _today():
        return _intraday_history_payload(code, date)
    return _intraday_payload(code)


@router.get("/{code}/profile")
def profile(code: str):
    return _profile_payload(astock.normalize_code(code))


@router.get("/{code}/overview")
@ttl_cache(TTL_REALTIME)
def overview(code: str):
    code = astock.normalize_code(code)
    return {
        "code": code,
        "quote": _quote_payload(code)["quote"],
        "info": _profile_payload(code)["info"],
        "kline": _kline_payload(code)["kline"],
    }


# ── 场内基金资料（ETF/LOF）─────────────────────────────────────────────
def _holdings_with_quotes(code: str) -> dict:
    """季报重仓 + 可报价持仓的实时涨跌/加权贡献。

    只给 A 股/美股持仓拉行情（fund.py 解析时已标 quoteable）；港股和海外
    交易所代码（如 513310 的 SK海力士/三星电子）没有当前行情源，保持 null
    而不是误用同数字的深市 A 股报价。
    """
    data = fund_service.fund_stock_holdings(code)
    if not data:
        return {}
    stocks = data.get("stocks") or []
    quote_codes = [s["code"] for s in stocks if s.get("quoteable", True)]
    quotes = astock.mixed_quote(quote_codes) if quote_codes else {}
    rows = []
    weighted = 0.0
    any_quote = False
    for s in stocks:
        quoteable = s.get("quoteable", True)
        quote = quotes.get(s["code"]) or {}
        change = quote.get("change_pct") if quoteable else None
        ratio = s.get("ratio") or 0
        contribution = None
        if change is not None:
            contribution = round(ratio * change / 100, 4)
            weighted += ratio * change / 100
            any_quote = True
        rows.append({
            **s,
            "price": quote.get("price") if quoteable and quote else None,
            "change_pct": change,
            "contribution": contribution,
        })
    return {
        "report_date": data.get("report_date") or "",
        "report_label": data.get("report_label") or "",
        "stocks": rows,
        "weighted_change_pct": round(weighted, 2) if any_quote else None,
        "total_ratio": round(sum(s.get("ratio") or 0 for s in stocks), 2),
    }


@router.get("/{code}/fund-info")
def fund_info(code: str):
    """ETF/LOF 详情：净值、IOPV 通常由 quote 端点给，这里补季报重仓、
    资产配置与近 30 日净值。非场内基金返回 is_fund=False，方便前端兜底。"""
    code = astock.normalize_code(code)
    if not astock.is_fund_code(code):
        return {"code": code, "is_fund": False}

    valuation = fund_service.fund_valuations([code]).get(code)
    with ThreadPoolExecutor(max_workers=2) as pool:
        alloc_f = pool.submit(fund_service.fund_asset_allocation, code)
        nav_f = pool.submit(fund_service.fund_nav_history, code, 30)
        holdings = _holdings_with_quotes(code)
        allocation, nav_history = alloc_f.result(), nav_f.result()
    return {
        "code": code,
        "is_fund": True,
        "valuation": valuation,
        "holdings": holdings or None,
        "asset_allocation": allocation or None,
        "nav_history": nav_history,
    }


# ── 资金流 ────────────────────────────────────────────────────────────
@router.get("/{code}/fundflow")
@ttl_cache(TTL_INTRADAY)
def fundflow(code: str):
    code = astock.normalize_code(code)
    # 分钟流（push2）与日线流（push2his）分属不同主机，em_get 下可并行
    with ThreadPoolExecutor(max_workers=2) as pool:
        minute_f = pool.submit(astock.eastmoney_fund_flow_minute, code)
        daily_f = pool.submit(astock.stock_fund_flow_120d, code)
        minute, daily = minute_f.result(), daily_f.result()
    main_total_20 = sum(d["main_net"] for d in daily[-20:]) if daily else 0
    return {"minute": minute, "daily": daily, "main_net_20d": main_total_20}


# ── 板块归属 ──────────────────────────────────────────────────────────
@router.get("/{code}/sectors")
@ttl_cache(TTL_INTRADAY)
def sectors(code: str):
    code = astock.normalize_code(code)
    return {"blocks": astock.eastmoney_concept_blocks(code),
            "hot_concepts": astock.em_hot_concept(code)}


# ── 财务三表 ──────────────────────────────────────────────────────────
@router.get("/{code}/financials")
@ttl_cache(TTL_SLOW)
def financials(code: str):
    code = astock.normalize_code(code)
    return {
        "lrb": astock.sina_financial_report(code, "lrb"),
        "fzb": astock.sina_financial_report(code, "fzb"),
        "llb": astock.sina_financial_report(code, "llb"),
        "snapshot": astock.mootdx_finance(code),
    }


# ── 估值 ──────────────────────────────────────────────────────────────
@router.get("/{code}/valuation")
@ttl_cache(TTL_INTRADAY)
def valuation(code: str):
    return astock.full_valuation(astock.normalize_code(code))


# ── 研报 ──────────────────────────────────────────────────────────────
@router.get("/{code}/reports")
@ttl_cache(TTL_SLOW)
def reports(code: str):
    return {"reports": astock.eastmoney_reports(astock.normalize_code(code))}


# ── 资金面（龙虎榜/两融/大宗/股东/分红/解禁） ───────────────────────────
@router.get("/{code}/capital")
@ttl_cache(TTL_SLOW)
def capital(code: str):
    code = astock.normalize_code(code)
    today = _today()
    return {
        "dragon_tiger": astock.dragon_tiger_board(code, today),
        "margin": astock.margin_trading(code, page_size=20),
        "block_trade": astock.block_trade(code, page_size=15),
        "holders": astock.holder_num_change(code),
        "dividends": astock.dividend_history(code, page_size=15),
        "lockup": astock.lockup_expiry(code, today),
    }


# ── 资金面渐进子端点 — 每个面板一个请求，前端并行加载、互不等待 ─────────
# 旧 /capital 聚合端点保留做兼容；全部走 datacenter 同一主机，拆开后浏览器
# 并发请求在服务端仍按 em_get 单主机队列串行，但每个面板独立缓存、独立渲染，
# 首屏不再等最慢的一个源。缓存键用 normalize 后的 code（SH600519/600519 共享）。
@ttl_cache(TTL_SLOW)
def _dragon_tiger_payload(code: str) -> dict:
    return astock.dragon_tiger_board(code, _today())


@ttl_cache(TTL_SLOW)
def _margin_payload(code: str) -> list:
    return astock.margin_trading(code, page_size=20)


@ttl_cache(TTL_SLOW)
def _block_trade_payload(code: str) -> list:
    return astock.block_trade(code, page_size=15)


@ttl_cache(TTL_SLOW)
def _holders_payload(code: str) -> list:
    return astock.holder_num_change(code)


@ttl_cache(TTL_SLOW)
def _dividends_payload(code: str) -> list:
    return astock.dividend_history(code, page_size=15)


@ttl_cache(TTL_SLOW)
def _lockup_payload(code: str) -> dict:
    return astock.lockup_expiry(code, _today())


@router.get("/{code}/dragon-tiger")
def dragon_tiger(code: str):
    return _dragon_tiger_payload(astock.normalize_code(code))


@router.get("/{code}/margin")
def margin(code: str):
    return _margin_payload(astock.normalize_code(code))


@router.get("/{code}/block-trade")
def block_trade(code: str):
    return _block_trade_payload(astock.normalize_code(code))


@router.get("/{code}/holders")
def holders(code: str):
    return _holders_payload(astock.normalize_code(code))


@router.get("/{code}/dividends")
def dividends(code: str):
    return _dividends_payload(astock.normalize_code(code))


@router.get("/{code}/lockup")
def lockup(code: str):
    return _lockup_payload(astock.normalize_code(code))


# ── 舆情（新闻 + 互动易） ──────────────────────────────────────────────
@router.get("/{code}/news")
@ttl_cache(TTL_INTRADAY)
def news(code: str):
    code = astock.normalize_code(code)
    # 东财新闻与巨潮互动易是两个独立源，并行取
    with ThreadPoolExecutor(max_workers=2) as pool:
        news_f = pool.submit(astock.eastmoney_stock_news, code)
        irm_f = pool.submit(astock.cninfo_irm, code)
        return {"news": news_f.result(), "irm": irm_f.result()}


# ── 公告 ──────────────────────────────────────────────────────────────
@router.get("/{code}/announcements")
@ttl_cache(TTL_SLOW)
def announcements(code: str):
    return {"announcements": astock.cninfo_announcements(astock.normalize_code(code))}


# ── AI 综合点评 ───────────────────────────────────────────────────────
@router.post("/{code}/ai-summary")
@ttl_cache(TTL_INTRADAY)
def ai_summary(code: str):
    code = astock.normalize_code(code)
    if astock.is_fund_code(code):
        return _fund_ai_summary(code)
    val = astock.full_valuation(code)
    info = astock.eastmoney_stock_info(code)
    blocks = astock.eastmoney_concept_blocks(code)
    daily = astock.stock_fund_flow_120d(code)
    main_20 = sum(d["main_net"] for d in daily[-20:]) / 1e8 if daily else 0
    facts = (
        f"名称={val.get('name')} 现价={val.get('price')} 总市值={val.get('mcap_yi')}亿\n"
        f"PE(TTM)={val.get('pe_ttm')} PB={val.get('pb')} 前向PE={val.get('pe_fwd')} "
        f"PEG={val.get('peg')} PE消化={val.get('digest_years')}年 机构覆盖={val.get('analyst_count')}家\n"
        f"行业={info.get('industry')}\n"
        f"所属板块={', '.join(blocks.get('concept_tags', [])[:12])}\n"
        f"近20日主力净流入≈{main_20:.2f}亿"
    )
    try:
        text = stock_summary(val.get("name", ""), code, facts)
        return {"ok": True, "summary": text, "facts": facts}
    except DeepSeekError as e:
        return {"ok": False, "error": str(e), "facts": facts}


def _fund_ai_summary(code: str) -> dict:
    """ETF/LOF 的 AI 点评：价格、IOPV/溢折价、资金流、季报重仓。"""
    quote = _quote_payload(code)["quote"]
    valuation = fund_service.fund_valuations([code]).get(code) or {}
    holdings = _holdings_with_quotes(code)
    daily = astock.stock_fund_flow_120d(code)
    main_20 = sum(d["main_net"] for d in daily[-20:]) / 1e8 if daily else 0
    top = "、".join(
        f"{s['name']}{s.get('ratio')}%"
        for s in (holdings.get("stocks") or [])[:5]
        if s.get("ratio") is not None
    ) or "暂无"
    facts = (
        f"类型={quote.get('instrument_type') or '场内基金'} "
        f"现价={quote.get('price')} 涨跌幅={quote.get('change_pct')}% "
        f"成交额={(quote.get('amount_wan') or 0) / 1e4:.2f}亿 "
        f"换手率={quote.get('turnover_pct')}% 量比={quote.get('vol_ratio')}\n"
        f"IOPV={quote.get('iopv')} 溢折价率={quote.get('premium_pct')}% "
        f"单位净值={quote.get('nav')}\n"
        f"最新净值={valuation.get('nav')} 净值日期={valuation.get('pdate')} "
        f"盘中估值={valuation.get('gsz')} 估值涨跌={valuation.get('gszzl')}%\n"
        f"前十大重仓（{holdings.get('report_label') or '暂无季报'}）：{top}\n"
        f"近20日主力净流入≈{main_20:.2f}亿"
    )
    try:
        name = quote.get("name") or valuation.get("name") or code
        text = fund_summary(name, code, facts)
        return {"ok": True, "summary": text, "facts": facts}
    except DeepSeekError as e:
        return {"ok": False, "error": str(e), "facts": facts}
