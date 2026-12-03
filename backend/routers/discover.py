"""板块搜索路由 — 按板块/主题词找相关个股。不需要登录（跟板块知识页一致，公开数据）。"""
from __future__ import annotations

import time

from fastapi import APIRouter

from config import TTL_SLOW
from services import astock
from services.deepseek import DeepSeekError, expand_board_keywords, recommend_stocks_for_theme

router = APIRouter(prefix="/api/discover", tags=["discover"])

# 官方板块名单完全匹配不到时（含东财板块接口本身不可用），用这个前缀标出一个
# "虚拟板块"，把 DeepSeek 直接推荐的个股包装成跟真实板块一样的两步查询流程
# （先 /boards 拿到一个可点的 tab，再 /board/{code}/stocks 拿成分股），
# 前端不需要为这条兜底路径另外开一套 UI。
AI_BOARD_PREFIX = "ai:"
_AI_STOCK_CACHE_TTL = 300  # 5 分钟：只为了同一次搜索的两次请求不重复调 DeepSeek

_board_index_cache: dict = {"data": [], "ts": 0.0}
_ai_stock_cache: dict[str, tuple[float, list[dict]]] = {}


def _board_index() -> list[dict]:
    """板块名单本身几乎不变，缓存整份列表（而不是缓存按 query 变化的路由结果），
    这样任意新的搜索词都能复用同一份缓存，不用每次都重新拉全市场板块。

    不用通用的 ttl_cache 装饰器：东财接口偶发连接级风控/超时会返回空列表，
    真实成功的板块名单不可能是空的——如果把这次空结果也缓存 1 小时，
    会让接下来一小时内的所有搜索都误判为"未找到"，即使网络已经恢复。
    这里手动缓存，只在拿到非空结果时才写入/复用缓存，空结果直接放行下次重试。
    """
    now = time.time()
    if _board_index_cache["data"] and (now - _board_index_cache["ts"]) < TTL_SLOW:
        return _board_index_cache["data"]
    data = astock.eastmoney_board_index()
    if data:
        _board_index_cache["data"] = data
        _board_index_cache["ts"] = now
    return data


def _match(query: str, boards: list[dict]) -> list[dict]:
    return [b for b in boards if query and query in b.get("name", "")]


def _recommend_stocks_cached(query: str) -> list[dict]:
    """给 DeepSeek 直接推荐个股加一层短时缓存，避免 /boards 判断要不要显示
    兜底 tab、和用户点开 tab 后 /board/{code}/stocks 取成分股，这两次请求
    对同一个搜索词重复调用一次 DeepSeek。"""
    now = time.time()
    hit = _ai_stock_cache.get(query)
    if hit and (now - hit[0]) < _AI_STOCK_CACHE_TTL:
        return hit[1]
    try:
        stocks = recommend_stocks_for_theme(query)
    except DeepSeekError:
        stocks = []
    if stocks:
        _ai_stock_cache[query] = (now, stocks)
    return stocks


@router.get("/boards")
def boards_route(q: str):
    query = (q or "").strip()
    if not query:
        return {"boards": [], "matched_by": "none"}
    index = _board_index()
    hits = _match(query, index)
    matched_by = "direct" if hits else "none"
    if not hits:
        try:
            keywords = expand_board_keywords(query)
        except DeepSeekError:
            keywords = []
        for kw in keywords:
            hits = _match(kw, index)
            if hits:
                matched_by = "ai_expand"
                break
    hits = sorted(hits, key=lambda b: b.get("change_pct", 0) or 0, reverse=True)
    if not hits:
        # 官方板块名单匹配不到——可能是这个主题真的没有对应板块，也可能是
        # 东财板块接口本身不可用（_board_index() 返回空）。两种情况都用同一层
        # 兜底：让 DeepSeek 直接推荐相关个股，完全绕开东财板块分类体系，
        # 后续行情仍然走腾讯接口（不依赖东财，更不容易被一起限流）。
        if _recommend_stocks_cached(query):
            matched_by = "ai_direct"
            hits = [{"code": f"{AI_BOARD_PREFIX}{query}",
                     "name": f"DeepSeek 推荐 · {query}", "change_pct": 0}]
    return {"boards": hits[:8], "matched_by": matched_by}


@router.get("/board/{board_code}/stocks")
def board_stocks_route(board_code: str):
    if board_code.startswith(AI_BOARD_PREFIX):
        query = board_code[len(AI_BOARD_PREFIX):]
        stocks = _recommend_stocks_cached(query)
    else:
        stocks = astock.eastmoney_board_constituents(board_code)
    if not stocks:
        return {"board_code": board_code, "rows": []}
    codes = [s["code"] for s in stocks if s.get("code")]
    q = astock.tencent_quote(codes)
    rows = []
    for s in stocks:
        info = q.get(s["code"], {})
        if not info:
            continue
        rows.append({
            "code": s["code"],
            "name": info.get("name") or s.get("name") or s["code"],
            "price": info.get("price", 0) or 0,
            "last_close": info.get("last_close", 0) or 0,
            "change_pct": info.get("change_pct", 0) or 0,
        })
    return {"board_code": board_code, "rows": rows}
