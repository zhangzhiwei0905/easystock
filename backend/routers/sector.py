"""板块知识路由 — 真实数据 + DeepSeek 产业链讲解 / 个股整体分析。"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query

from cache import ttl_cache
from config import TTL_AI, TTL_BOARD, TTL_INTRADAY, TTL_LEADERS
from services import astock, sector_leaders
from services.deepseek import DeepSeekError, sector_chain, stock_analysis

router = APIRouter(prefix="/api/sector", tags=["sector"])


@router.get("/industries")
@ttl_cache(TTL_BOARD)
def industries():
    """全行业涨跌排名（用于板块页的真实数据底座）。"""
    return astock.industry_comparison(top_n=30)


@router.get("/leaders")
def leaders():
    """板块龙头清单（静态维护数据，附上市板与涨跌幅限制标注）。"""
    return {"sectors": sector_leaders.sectors_with_board()}


@router.get("/leader-quotes")
@ttl_cache(TTL_LEADERS)
def leader_quotes():
    """全部龙头股实时行情（腾讯批量不限流；前端 5s 轮询，4s 缓存合并多端请求）。"""
    codes = sector_leaders.all_codes()
    quotes: dict = {}
    for i in range(0, len(codes), 40):          # 腾讯批量单次上限内分片
        quotes.update(astock.tencent_quote(codes[i:i + 40]))
    return {"quotes": quotes}


@router.post("/ai-chain")
@ttl_cache(TTL_AI)
def ai_chain(name: str):
    """DeepSeek 生成产业链上下游讲解。前端传 ?name=光通信。"""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "板块/概念名不能为空"}
    # 真实数据印证：从全行业排名里找名称包含关键字的行业
    comp = astock.industry_comparison(top_n=100)
    hint_rows = [r for r in (comp.get("top", []) + comp.get("bottom", []))
                 if name in str(r.get("name", ""))]
    hint = ""
    if hint_rows:
        r0 = hint_rows[0]
        hint = (f"行业『{r0['name']}』当日涨跌幅 {r0['change_pct']}%，"
                f"领涨股 {r0.get('leader','')}，上涨{r0.get('up_count')}家/下跌{r0.get('down_count')}家。")
    try:
        text = sector_chain(name, hint)
        return {"ok": True, "name": name, "chain": text, "data_hint": hint}
    except DeepSeekError as e:
        return {"ok": False, "error": str(e)}


def _resolve_code(raw: str) -> str:
    """输入可能是代码(600519 / sh600519)或名称(贵州茅台)，统一解析为 6 位代码。"""
    raw = (raw or "").strip()
    if not raw:
        return ""
    if len(re.sub(r"\D", "", raw)) >= 6:        # 含 6 位以上数字 → 当作代码
        return astock.normalize_code(raw)
    hit = astock.search_stocks(raw, limit=1)     # 否则按名称/拼音搜索
    return astock.normalize_code(hit[0]["code"]) if hit else ""


def _kline_trend(kline: dict) -> dict:
    """从日K线计算近 5/20/60 个交易日涨跌幅。"""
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

    return {"chg_5d": chg(5), "chg_20d": chg(20), "chg_60d": chg(60),
            "bars": len(closes)}


@router.post("/stock-analysis")
@ttl_cache(TTL_INTRADAY)
def stock_analysis_route(code: str):
    """个股整体分析：行情概览 + 走势 + 五档盘口 + 近期新闻 + DeepSeek 综合判断。

    前端传 ?code=600519 或 ?code=贵州茅台。
    数据抓取成功即 ok=True 并返回结构化面板数据；AI 综合判断单独放在
    analysis 字段，失败时 analysis_error 给出原因（不影响面板展示）。
    """
    norm = _resolve_code(code)
    if not norm:
        return {"ok": False, "error": f"未找到股票：{(code or '').strip()}"}
    quote = astock.tencent_quote([norm]).get(norm, {})
    if not quote or not quote.get("price"):
        return {"ok": False, "error": f"未获取到行情数据：{norm}"}

    trend = _kline_trend(astock.baidu_kline_with_ma(norm))
    news = astock.eastmoney_stock_news(norm, page_size=10)
    name = quote.get("name") or norm

    def _pankou(side: list, label: str) -> str:
        parts = [f"{label}{i + 1} {x['price']}×{int(x['vol'])}手"
                 for i, x in enumerate(side) if x.get("price")]
        return " | ".join(parts) or "（无）"

    news_lines = "\n".join(f"- [{n['time']}] {n['title']}" for n in news[:8])
    facts = (
        f"现价={quote.get('price')} 昨收={quote.get('last_close')} "
        f"涨跌幅={quote.get('change_pct')}% 今开={quote.get('open')} "
        f"最高={quote.get('high')} 最低={quote.get('low')}\n"
        f"PE(TTM)={quote.get('pe_ttm')} PB={quote.get('pb')} "
        f"总市值={quote.get('mcap_yi')}亿 流通市值={quote.get('float_mcap_yi')}亿 "
        f"换手率={quote.get('turnover_pct')}% 量比={quote.get('vol_ratio')}\n"
        f"近期涨跌幅：5日={trend.get('chg_5d')}% / 20日={trend.get('chg_20d')}% "
        f"/ 60日={trend.get('chg_60d')}%\n"
        f"五档买盘：{_pankou(quote.get('bids', []), '买')}\n"
        f"五档卖盘：{_pankou(quote.get('asks', []), '卖')}\n"
        f"近期新闻：\n{news_lines or '（暂无）'}"
    )

    analysis, analysis_error = "", ""
    try:
        analysis = stock_analysis(name, norm, facts)
    except DeepSeekError as e:
        analysis_error = str(e)

    return {"ok": True, "code": norm, "name": name, "quote": quote,
            "trend": trend, "news": news[:10], "analysis": analysis,
            "analysis_error": analysis_error, "facts": facts}
