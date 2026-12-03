"""多源实时财经快讯聚合服务（东方财富 / 财联社 / 华尔街见闻）。

- 东财经 services/astock.py::em_get() 限流，不直连东财域名；
- 各源独立超时隔离，失败时保留上次非空快照（不缓存空结果）；
- 跨源 10 分钟窗口内高相似快讯自动合并，保留优先条目与关联个股。
"""
from __future__ import annotations

import hashlib
import html
import logging
import re
import sqlite3
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

from config import TTL_NEWS, TTL_NEWS_DIGEST
from services import astock, deepseek
from services.db import get_conn

logger = logging.getLogger(__name__)

_SHANGHAI_TZ = timezone(timedelta(hours=8))

SOURCES: tuple[str, ...] = ("cls", "eastmoney", "wallstreetcn")
SOURCE_LABELS: dict[str, str] = {
    "cls": "财联社",
    "eastmoney": "东方财富",
    "wallstreetcn": "华尔街见闻",
}
CATEGORIES: tuple[str, ...] = ("all", "a_stock", "macro", "global")

_FORCE_REFRESH_COOLDOWN = 5.0
_DEDUP_WINDOW_SECONDS = 600
_UPSTREAM_FETCH_LIMIT = 50
_QUOTE_ENRICH_CAP = 40

_WSCN_CHANNEL_LABELS: dict[str, str] = {
    "a-stock-channel": "A股",
    "a_stock": "A股",
    "us-stock-channel": "美股",
    "us_stock": "美股",
    "macro-channel": "宏观",
    "commodity-channel": "商品",
    "forex-channel": "外汇",
    "tech-channel": "科技",
}

_MACRO_KEYWORDS = (
    "央行", "降息", "降准", "利率", "cpi", "ppi", "gdp", "社融", "pmi",
    "财政", "货币政策", "发改委", "国务院", "证监会", "银保监", "金融监管",
    "融资余额", "国债", "逆回购", "mlf", "lpr", "宏观", "统计局", "海关",
    "进出口", "消费", "通胀", "就业", "非农", "美联储", "欧洲央行", "日本央行",
)

_GLOBAL_KEYWORDS = (
    "美联储", "美股", "纳斯达克", "道指", "标普", "欧洲", "欧元", "英镑",
    "日元", "日本", "韩国", "新加坡", "印度", "俄乌", "中东", "原油", "布伦特",
    "wti", "现货黄金", "现货白银", "现货钯金", "comex", "lme", "海外",
    "华尔街", "特斯拉", "英伟达", "微软", "苹果", "谷歌", "openai", "spacex",
    "asml", "阿斯麦", "台积电", "汇率", "美元指数",
)

_ASTOCK_KEYWORDS = (
    "a股", "沪指", "深成指", "创业板", "科创板", "北交所", "涨停", "跌停",
    "连板", "两市", "成交额", "主力资金", "北向", "龙虎榜", "etf", "公募",
    "券商", "ipo", "定增", "回购", "减持", "增持", "分红", "业绩预告",
    "年报", "季报", "中报", "上市公司", "互动易",
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_EM_STOCK_RE = re.compile(r"^(?:0|1)\.(\d{6})$")
_CLS_AUTHOR_EXT_RE = re.compile(r"(?:sh|sz|bj)?(\d{6})@@([^#]+)")
_WSCN_SYMBOL_RE = re.compile(r"^(?:(\d{6})\.(?:SS|SZ|BJ)|(?:sh|sz|bj)?(\d{6}))$", re.IGNORECASE)
_SIX_DIGIT_RE = re.compile(r"(?:sh|sz|bj)?(\d{6})", re.IGNORECASE)
_CLS_PREFIX_RE = re.compile(r"^(?:【[^】]{1,40}】|财联社\d+月\d+日电[，,：:\s]*)")
_NON_WORD_RE = re.compile(r"[\s\W_]+")


def _empty_slot() -> dict:
    return {
        "items": [],
        "ts": 0.0,
        "updated_at": None,
        "ok": True,
        "error": None,
    }


_CACHE_LOCK = threading.Lock()
_SOURCE_CACHE: dict[str, dict] = {src: _empty_slot() for src in SOURCES}
_STOCK_NAME_CACHE: dict[str, str] = {}
_DIGEST_CACHE: dict[tuple[str, int], dict] = {}


def clear_news_cache() -> None:
    """清空快讯缓存、股票名称缓存与 AI 速览缓存（测试与重置用）。"""
    with _CACHE_LOCK:
        for src in SOURCES:
            _SOURCE_CACHE[src] = _empty_slot()
        _STOCK_NAME_CACHE.clear()
        _DIGEST_CACHE.clear()


def _strip_html(text: str) -> str:
    if not text:
        return ""
    cleaned = html.unescape(_HTML_TAG_RE.sub("", text))
    return re.sub(r"\s+", " ", cleaned).strip()


def _strip_dup_title(title: str, body: str) -> str:
    body = (body or "").strip()
    title = (title or "").strip()
    if title and body.startswith(f"【{title}】"):
        rest = body[len(title) + 2 :].lstrip(" ，,：:\n")
        return rest or body
    return body


def _format_ts(ts: int) -> str:
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, tz=_SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S")


def _parse_shanghai_dt(dt_str: str) -> int:
    s = (dt_str or "").strip()
    if not s:
        return 0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(s, fmt).replace(tzinfo=_SHANGHAI_TZ)
            return int(dt.timestamp())
        except ValueError:
            continue
    return 0


def _is_valid_ashare_code(code: str) -> bool:
    return len(code) == 6 and code.isdigit() and code.startswith(("0", "3", "6", "4", "8"))


def _infer_category(
    title: str,
    summary: str,
    stocks: list[dict],
    hints: list[str] | None = None,
) -> str:
    text = f"{title} {summary} {' '.join(hints or [])}".lower()
    if stocks or any(k in text for k in _ASTOCK_KEYWORDS):
        return "a_stock"
    if any(k in text for k in _MACRO_KEYWORDS):
        return "macro"
    if any(k in text for k in _GLOBAL_KEYWORDS):
        return "global"
    if hints:
        joined = " ".join(hints).lower()
        if "macro" in joined or "宏观" in joined:
            return "macro"
        if "a_stock" in joined or "a-stock" in joined or "a股" in joined:
            return "a_stock"
        if "us_stock" in joined or "us-stock" in joined or "forex" in joined or "commodity" in joined:
            return "global"
    return "a_stock" if "中国" in text or "国内" in text else "global"


def _cls_sign(params: dict[str, str]) -> str:
    """计算财联社 Web 接口 sign：MD5(SHA1(sorted_query_string))。"""
    sorted_items = sorted(params.items(), key=lambda kv: kv[0])
    qs = urllib.parse.urlencode(sorted_items)
    sha1_hex = hashlib.sha1(qs.encode("utf-8")).hexdigest()
    return hashlib.md5(sha1_hex.encode("utf-8")).hexdigest()


def _fetch_eastmoney(limit: int = _UPSTREAM_FETCH_LIMIT) -> tuple[list[dict], bool, str | None]:
    """拉取东方财富 7x24 快讯并归一化。"""
    res = astock.eastmoney_global_news(fast_column="102", page_size=limit)
    raw_items = res.get("items") or []
    if not raw_items:
        return ([], False, "东财快讯返回为空")

    items: list[dict] = []
    for it in raw_items:
        code_id = str(it.get("code") or it.get("real_sort") or "").strip()
        title = _strip_html(it.get("title") or "")
        summary = _strip_dup_title(title, _strip_html(it.get("summary") or ""))
        if not title and not summary:
            continue
        show_time = (it.get("show_time") or "").strip()
        ts = _parse_shanghai_dt(show_time)
        published_at = show_time or _format_ts(ts)
        importance = "high" if int(it.get("title_color") or 0) != 0 else "normal"

        stocks: list[dict] = []
        seen_codes: set[str] = set()
        for raw_stock in it.get("stock_list") or []:
            m = _EM_STOCK_RE.match(str(raw_stock).strip())
            if not m:
                continue
            sc = m.group(1)
            if _is_valid_ashare_code(sc) and sc not in seen_codes:
                seen_codes.add(sc)
                stocks.append({"code": sc, "name": ""})

        item_id = code_id or str(ts)
        items.append({
            "id": f"eastmoney:{item_id}",
            "source": "eastmoney",
            "source_label": SOURCE_LABELS["eastmoney"],
            "also_sources": [],
            "title": title,
            "summary": summary or title,
            "published_at": published_at,
            "timestamp": ts,
            "importance": importance,
            "category": _infer_category(title, summary, stocks),
            "tags": [],
            "stocks": stocks,
            "url": (it.get("url") or "").strip(),
        })

    if not items:
        return ([], False, "东财快讯解析结果为空")
    return (items, True, None)


def _extract_cls_stocks(it: dict) -> list[dict]:
    stocks_by_code: dict[str, dict] = {}

    for s in it.get("stock_list") or []:
        if not isinstance(s, dict):
            continue
        raw_code = str(s.get("StockID") or s.get("stock_id") or s.get("code") or "").strip()
        m = _SIX_DIGIT_RE.search(raw_code)
        if not m:
            continue
        code = m.group(1)
        if not _is_valid_ashare_code(code):
            continue
        name = str(s.get("name") or s.get("StockName") or s.get("stock_name") or "").strip()
        prev = stocks_by_code.get(code)
        if not prev or (name and not prev["name"]):
            stocks_by_code[code] = {"code": code, "name": name}

    author_ext = str(it.get("author_extends") or "").strip()
    if author_ext:
        for code, name in _CLS_AUTHOR_EXT_RE.findall(author_ext):
            if not _is_valid_ashare_code(code):
                continue
            clean_name = name.strip()
            prev = stocks_by_code.get(code)
            if not prev or (clean_name and not prev["name"]):
                stocks_by_code[code] = {"code": code, "name": clean_name}

    return list(stocks_by_code.values())


def _fetch_cls(limit: int = _UPSTREAM_FETCH_LIMIT) -> tuple[list[dict], bool, str | None]:
    """拉取财联社电报并归一化。"""
    url = "https://www.cls.cn/v1/roll/get_roll_list"
    params = {
        "app": "CailianpressWeb",
        "category": "",
        "lastTime": "",
        "os": "web",
        "refresh_type": "1",
        "rn": str(limit),
        "sv": "8.4.6",
    }
    params["sign"] = _cls_sign(params)
    headers = {"User-Agent": astock.UA, "Referer": "https://www.cls.cn/telegraph"}

    try:
        r = requests.get(url, params=params, headers=headers, timeout=6)
        if r.status_code != 200:
            return ([], False, f"财联社 HTTP {r.status_code}")
        d = r.json()
    except Exception as e:
        logger.warning("cls fetch failed: %s", e)
        return ([], False, f"财联社请求失败: {type(e).__name__}")

    if d.get("errno") != 0:
        return ([], False, f"财联社接口异常: {d.get('errno')}")

    roll_data = (d.get("data") or {}).get("roll_data") or []
    items: list[dict] = []
    for it in roll_data:
        if not isinstance(it, dict):
            continue
        if int(it.get("is_ad") or 0) == 1:
            continue

        title = _strip_html(it.get("title") or "")
        raw_body = it.get("content") or it.get("brief") or ""
        summary = _strip_dup_title(title, _strip_html(raw_body))
        if not title and not summary:
            continue

        ts = int(it.get("ctime") or 0)
        published_at = _format_ts(ts)
        level = str(it.get("level") or "").upper()
        importance = "high" if (level in ("A", "B") or int(it.get("bold") or 0) == 1) else "normal"

        stocks = _extract_cls_stocks(it)

        tags: list[str] = []
        seen_tags: set[str] = set()
        for subj in it.get("subjects") or []:
            if not isinstance(subj, dict):
                continue
            name = str(subj.get("subject_name") or "").strip()
            if name and name not in seen_tags:
                seen_tags.add(name)
                tags.append(name)
            if len(tags) >= 3:
                break

        item_id = it.get("id") or ts
        item_url = f"https://www.cls.cn/detail/{item_id}" if it.get("id") else str(it.get("shareurl") or "")
        items.append({
            "id": f"cls:{item_id}",
            "source": "cls",
            "source_label": SOURCE_LABELS["cls"],
            "also_sources": [],
            "title": title,
            "summary": summary or title,
            "published_at": published_at,
            "timestamp": ts,
            "importance": importance,
            "category": _infer_category(title, summary, stocks, tags),
            "tags": tags,
            "stocks": stocks,
            "url": item_url,
        })

    if not items:
        return ([], False, "财联社返回为空")
    return (items, True, None)


def _fetch_wallstreetcn(limit: int = _UPSTREAM_FETCH_LIMIT) -> tuple[list[dict], bool, str | None]:
    """拉取华尔街见闻 7x24 快讯并归一化。"""
    url = "https://api-one-wscn.awtmt.com/apiv1/content/lives"
    params = {
        "channel": "global-channel",
        "client": "pc",
        "limit": str(limit),
        "first_page": "true",
        "accept": "live,vip-live",
    }
    headers = {"User-Agent": astock.UA, "Referer": "https://wallstreetcn.com/live/global"}

    try:
        r = requests.get(url, params=params, headers=headers, timeout=6)
        if r.status_code != 200:
            return ([], False, f"华尔街见闻 HTTP {r.status_code}")
        d = r.json()
    except Exception as e:
        logger.warning("wallstreetcn fetch failed: %s", e)
        return ([], False, f"华尔街见闻请求失败: {type(e).__name__}")

    raw_items = (d.get("data") or {}).get("items") or []
    items: list[dict] = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        title = _strip_html(it.get("title") or "")
        raw_text = (it.get("content_text") or "").strip()
        summary = raw_text if raw_text else _strip_html(it.get("content") or "")
        summary = _strip_dup_title(title, summary)
        if not title and not summary:
            continue

        ts = int(it.get("display_time") or 0)
        published_at = _format_ts(ts)
        importance = "high" if int(it.get("score") or 1) >= 2 else "normal"

        stocks: list[dict] = []
        seen_codes: set[str] = set()
        for sym in it.get("symbols") or []:
            if not isinstance(sym, dict):
                continue
            key = str(sym.get("key") or sym.get("symbol") or "").strip()
            m = _WSCN_SYMBOL_RE.match(key)
            if not m:
                continue
            code = m.group(1) or m.group(2)
            if code and _is_valid_ashare_code(code) and code not in seen_codes:
                seen_codes.add(code)
                stocks.append({"code": code, "name": str(sym.get("name") or "").strip()})

        tags: list[str] = []
        seen_tags: set[str] = set()
        channels = [str(ch) for ch in (it.get("channels") or []) if ch]
        for ch in channels:
            label = _WSCN_CHANNEL_LABELS.get(ch)
            if label and label not in seen_tags:
                seen_tags.add(label)
                tags.append(label)
        for tg in it.get("tags") or []:
            tname = str(tg.get("name") if isinstance(tg, dict) else tg).strip()
            if tname and tname not in seen_tags:
                seen_tags.add(tname)
                tags.append(tname)
            if len(tags) >= 3:
                break

        item_id = it.get("id") or ts
        item_url = str(it.get("uri") or f"https://wallstreetcn.com/livenews/{item_id}").strip()
        items.append({
            "id": f"wallstreetcn:{item_id}",
            "source": "wallstreetcn",
            "source_label": SOURCE_LABELS["wallstreetcn"],
            "also_sources": [],
            "title": title,
            "summary": summary or title,
            "published_at": published_at,
            "timestamp": ts,
            "importance": importance,
            "category": _infer_category(title, summary, stocks, channels + tags),
            "tags": tags[:3],
            "stocks": stocks,
            "url": item_url,
        })

    if not items:
        return ([], False, "华尔街见闻返回为空")
    return (items, True, None)


_FETCHERS = {
    "eastmoney": _fetch_eastmoney,
    "cls": _fetch_cls,
    "wallstreetcn": _fetch_wallstreetcn,
}


def _enrich_stock_names(items: list[dict]) -> None:
    """批量补全缺少名称的 A 股关联标的（复用腾讯行情接口，不占用东财配额）。"""
    missing: list[str] = []
    with _CACHE_LOCK:
        for item in items:
            for s in item.get("stocks") or []:
                code = s.get("code") or ""
                if not code:
                    continue
                if s.get("name"):
                    _STOCK_NAME_CACHE.setdefault(code, s["name"])
                elif code not in _STOCK_NAME_CACHE and code not in missing:
                    missing.append(code)
                    if len(missing) >= _QUOTE_ENRICH_CAP:
                        break
            if len(missing) >= _QUOTE_ENRICH_CAP:
                break

    if missing:
        try:
            quotes = astock.tencent_quote(missing) or {}
        except Exception:
            quotes = {}
        with _CACHE_LOCK:
            for code in missing:
                q_info = quotes.get(code) or {}
                name = str(q_info.get("name") or "").strip()
                if name:
                    _STOCK_NAME_CACHE[code] = name

    with _CACHE_LOCK:
        for item in items:
            for s in item.get("stocks") or []:
                if not s.get("name"):
                    code = s.get("code") or ""
                    s["name"] = _STOCK_NAME_CACHE.get(code, code)


def _normalize_text(text: str) -> str:
    cleaned = _CLS_PREFIX_RE.sub("", (text or "").strip())
    return _NON_WORD_RE.sub("", cleaned.lower())


def _normalize_dedup_fields(item: dict) -> tuple[str, str]:
    norm_title = _normalize_text(item.get("title") or "")
    norm_summary = _normalize_text(item.get("summary") or "")
    body = norm_summary or norm_title
    return (norm_title, body)


def _texts_match(a: str, b: str, min_len: int = 12, prefix_len: int = 24) -> bool:
    if len(a) < min_len or len(b) < min_len:
        return False
    if len(a) >= prefix_len and len(b) >= prefix_len and a[:prefix_len] == b[:prefix_len]:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    return len(shorter) >= 14 and shorter in longer


def _is_similar_news(a: dict, fields_a: tuple[str, str], b: dict, fields_b: tuple[str, str]) -> bool:
    if a["source"] == b["source"]:
        return False
    if abs((a.get("timestamp") or 0) - (b.get("timestamp") or 0)) > _DEDUP_WINDOW_SECONDS:
        return False
    title_a, body_a = fields_a
    title_b, body_b = fields_b
    if _texts_match(body_a, body_b, min_len=12, prefix_len=24):
        return True
    if _texts_match(title_a, title_b, min_len=12, prefix_len=18):
        return True
    return False


def _item_priority(item: dict) -> tuple[int, int, int]:
    return (
        1 if item.get("importance") == "high" else 0,
        len(item.get("stocks") or []),
        len(item.get("summary") or ""),
    )


def _merge_items(primary: dict, secondary: dict) -> dict:
    merged = {
        **primary,
        "also_sources": list(primary.get("also_sources") or []),
        "stocks": [dict(s) for s in (primary.get("stocks") or [])],
        "tags": list(primary.get("tags") or []),
    }
    sec_label = secondary.get("source_label")
    if sec_label and sec_label != merged.get("source_label") and sec_label not in merged["also_sources"]:
        merged["also_sources"].append(sec_label)
    for lbl in secondary.get("also_sources") or []:
        if lbl and lbl != merged.get("source_label") and lbl not in merged["also_sources"]:
            merged["also_sources"].append(lbl)

    if secondary.get("importance") == "high":
        merged["importance"] = "high"

    seen_codes = {s["code"]: idx for idx, s in enumerate(merged["stocks"])}
    for s in secondary.get("stocks") or []:
        code = s["code"]
        if code not in seen_codes:
            seen_codes[code] = len(merged["stocks"])
            merged["stocks"].append(dict(s))
        elif s.get("name") and merged["stocks"][seen_codes[code]].get("name") == code:
            merged["stocks"][seen_codes[code]]["name"] = s["name"]

    for t in secondary.get("tags") or []:
        if t not in merged["tags"] and len(merged["tags"]) < 3:
            merged["tags"].append(t)

    return merged


def _dedup_items(sorted_items: list[dict]) -> list[dict]:
    """跨源去重折叠：假设输入已按 timestamp 倒序排列。"""
    kept: list[dict] = []
    kept_norms: list[tuple[str, str]] = []

    for item in sorted_items:
        norm = _normalize_dedup_fields(item)
        matched_idx: int | None = None
        for idx in range(len(kept) - 1, -1, -1):
            prev = kept[idx]
            if (prev.get("timestamp") or 0) - (item.get("timestamp") or 0) > _DEDUP_WINDOW_SECONDS:
                break
            if _is_similar_news(prev, kept_norms[idx], item, norm):
                matched_idx = idx
                break

        if matched_idx is None:
            kept.append({
                **item,
                "also_sources": list(item.get("also_sources") or []),
                "stocks": [dict(s) for s in (item.get("stocks") or [])],
                "tags": list(item.get("tags") or []),
            })
            kept_norms.append(norm)
        else:
            existing = kept[matched_idx]
            if _item_priority(item) > _item_priority(existing):
                kept[matched_idx] = _merge_items(item, existing)
                kept_norms[matched_idx] = norm
            else:
                kept[matched_idx] = _merge_items(existing, item)

    return kept


def _refresh_sources(target_sources: list[str], force_refresh: bool) -> None:
    now = time.time()
    to_fetch: list[str] = []
    with _CACHE_LOCK:
        for src in target_sources:
            slot = _SOURCE_CACHE[src]
            age = now - slot["ts"]
            if not slot["items"]:
                to_fetch.append(src)
            elif force_refresh and age >= _FORCE_REFRESH_COOLDOWN:
                to_fetch.append(src)
            elif age >= TTL_NEWS:
                to_fetch.append(src)

    if not to_fetch:
        return

    def _run_one(src: str) -> tuple[str, list[dict], bool, str | None]:
        fetcher = _FETCHERS[src]
        try:
            items, ok, err = fetcher(_UPSTREAM_FETCH_LIMIT)
        except Exception as e:
            logger.warning("news fetcher %s raised unexpectedly: %s", src, e)
            items, ok, err = ([], False, f"{SOURCE_LABELS[src]}抓取异常")
        if ok and items:
            _enrich_stock_names(items)
        return (src, items, ok, err)

    results: list[tuple[str, list[dict], bool, str | None]] = []
    if len(to_fetch) == 1:
        results.append(_run_one(to_fetch[0]))
    else:
        with ThreadPoolExecutor(max_workers=len(to_fetch)) as pool:
            for res in pool.map(_run_one, to_fetch):
                results.append(res)

    done_at = time.time()
    updated_str = datetime.fromtimestamp(done_at, tz=_SHANGHAI_TZ).strftime("%H:%M:%S")
    with _CACHE_LOCK:
        for src, items, ok, err in results:
            prev = _SOURCE_CACHE[src]
            if ok and items:
                _SOURCE_CACHE[src] = {
                    "items": items,
                    "ts": done_at,
                    "updated_at": updated_str,
                    "ok": True,
                    "error": None,
                }
            else:
                # 绝不缓存空结果：保留上次有效数据，状态降级为 stale / error
                _SOURCE_CACHE[src] = {
                    "items": prev["items"],
                    "ts": done_at,
                    "updated_at": prev["updated_at"],
                    "ok": False,
                    "error": err or f"{SOURCE_LABELS[src]}暂不可用",
                }


def _matches_query(item: dict, q_lower: str) -> bool:
    if q_lower in (item.get("title") or "").lower():
        return True
    if q_lower in (item.get("summary") or "").lower():
        return True
    for tag in item.get("tags") or []:
        if q_lower in tag.lower():
            return True
    for stock in item.get("stocks") or []:
        if q_lower in (stock.get("code") or "").lower() or q_lower in (stock.get("name") or "").lower():
            return True
    return False


def get_user_tracked_stocks(user_id: int, scope: str = "all_tracked") -> dict[str, dict]:
    """读取用户的持仓、明日关注及自定义自选股票池，返回 {code: {code, name, relations}}。"""
    tracked: dict[str, dict] = {}
    relation_order = {"持仓": 0, "明日关注": 1, "自选": 2}

    def _add(code_raw: str, name_raw: str, relation: str) -> None:
        code = astock.normalize_code(code_raw)
        if not _is_valid_ashare_code(code):
            return
        name = str(name_raw or "").strip()
        if not name:
            with _CACHE_LOCK:
                name = _STOCK_NAME_CACHE.get(code, "")
        entry = tracked.get(code)
        if entry is None:
            tracked[code] = {"code": code, "name": name, "relations": [relation]}
        else:
            if name and not entry["name"]:
                entry["name"] = name
            if relation not in entry["relations"]:
                entry["relations"].append(relation)
                entry["relations"].sort(key=lambda r: relation_order.get(r, 99))

    try:
        with get_conn() as conn:
            try:
                rows = conn.execute(
                    "SELECT code, name FROM holdings WHERE user_id=? AND shares > 0",
                    (user_id,),
                ).fetchall()
                for row in rows:
                    _add(row["code"], row["name"], "持仓")
            except sqlite3.OperationalError:
                pass

            if scope in ("holdings_and_watchlist", "all_tracked"):
                try:
                    rows = conn.execute(
                        "SELECT gs.code, gs.name, g.is_reserved "
                        "FROM group_stocks gs "
                        "JOIN groups g ON g.id = gs.group_id "
                        "WHERE g.user_id=?",
                        (user_id,),
                    ).fetchall()
                    for row in rows:
                        is_reserved = bool(row["is_reserved"])
                        if is_reserved:
                            _add(row["code"], row["name"], "明日关注")
                        elif scope == "all_tracked":
                            _add(row["code"], row["name"], "自选")
                except sqlite3.OperationalError:
                    pass
    except sqlite3.OperationalError:
        return {}

    return tracked


def _clean_match_name(name: str) -> str:
    cleaned = re.sub(r"\s+", "", str(name or ""))
    cleaned = re.sub(r"^\*?ST", "", cleaned, flags=re.IGNORECASE)
    return cleaned if len(cleaned) >= 2 else ""


def match_item_against_tracked(item: dict, tracked: dict[str, dict]) -> list[dict]:
    """将单条快讯与用户跟踪股票池做关联股 + 正文文本双路匹配。"""
    if not tracked:
        return []

    hits: dict[str, dict] = {}
    for stock in item.get("stocks") or []:
        code = str(stock.get("code") or "").strip()
        if code in tracked:
            entry = tracked[code]
            hits[code] = {
                "code": code,
                "name": entry["name"] or str(stock.get("name") or "").strip() or code,
                "relations": list(entry["relations"]),
            }

    text = f"{item.get('title') or ''} {item.get('summary') or ''}"
    for code, entry in tracked.items():
        if code in hits:
            continue
        clean_name = _clean_match_name(entry.get("name") or "")
        if code in text or (clean_name and clean_name in text):
            hits[code] = {
                "code": code,
                "name": entry["name"] or code,
                "relations": list(entry["relations"]),
            }

    return sorted(
        hits.values(),
        key=lambda m: (0 if "持仓" in m["relations"] else (1 if "明日关注" in m["relations"] else 2), m["code"]),
    )


def item_dedup_key(item: dict) -> str:
    """生成用于跨源推送去重的归一化文本指纹。"""
    norm = _normalize_text(item.get("title") or item.get("summary") or "")
    return norm[:32] if norm else str(item.get("id") or "")


def get_news_feed(
    source: str = "all",
    category: str = "all",
    important_only: bool = False,
    q: str = "",
    before: int | None = None,
    limit: int = 50,
    force_refresh: bool = False,
    user_id: int | None = None,
    mine_only: bool = False,
) -> dict:
    """获取归一化、去重并过滤后的实时财经快讯流。"""
    target_sources = list(SOURCES) if source == "all" else [source]
    _refresh_sources(target_sources, force_refresh=force_refresh)

    merged_raw: list[dict] = []
    sources_status: list[dict] = []
    with _CACHE_LOCK:
        for src in SOURCES:
            slot = _SOURCE_CACHE[src]
            has_items = len(slot["items"]) > 0
            if slot["ok"] and has_items:
                status = "ok"
            elif not slot["ok"] and has_items:
                status = "stale"
            elif not slot["ok"]:
                status = "error"
            else:
                status = "idle"
            sources_status.append({
                "source": src,
                "label": SOURCE_LABELS[src],
                "status": status,
                "count": len(slot["items"]),
                "updated_at": slot["updated_at"],
                "error": slot["error"],
            })
            if src in target_sources:
                merged_raw.extend(slot["items"])

    merged_raw.sort(
        key=lambda it: (
            int(it.get("timestamp") or 0),
            1 if it.get("importance") == "high" else 0,
            str(it.get("id") or ""),
        ),
        reverse=True,
    )

    items = _dedup_items(merged_raw) if len(target_sources) > 1 else [
        {
            **it,
            "also_sources": list(it.get("also_sources") or []),
            "stocks": [dict(s) for s in (it.get("stocks") or [])],
            "tags": list(it.get("tags") or []),
        }
        for it in merged_raw
    ]

    if user_id is not None:
        tracked = get_user_tracked_stocks(user_id, scope="all_tracked")
        for it in items:
            it["matched_mine"] = match_item_against_tracked(it, tracked)

        # 切换单源时，若全市场缓存已有数据，仍基于全源做右侧命中汇总，避免右侧数字随切换数据源抖动
        summary_source_items = items
        if len(target_sources) == 1:
            all_cached_raw: list[dict] = []
            with _CACHE_LOCK:
                for src in SOURCES:
                    all_cached_raw.extend(_SOURCE_CACHE[src]["items"])
            if len(all_cached_raw) > len(merged_raw):
                all_cached_raw.sort(
                    key=lambda it: (
                        int(it.get("timestamp") or 0),
                        1 if it.get("importance") == "high" else 0,
                        str(it.get("id") or ""),
                    ),
                    reverse=True,
                )
                summary_source_items = _dedup_items(all_cached_raw)
                for it in summary_source_items:
                    it["matched_mine"] = match_item_against_tracked(it, tracked)

        all_matched = [it for it in summary_source_items if it.get("matched_mine")]
        holding_matched = [
            it for it in all_matched
            if any("持仓" in m["relations"] for m in it["matched_mine"])
        ]
        mine_summary = {
            "logged_in": True,
            "tracked_count": len(tracked),
            "matched_count": len(all_matched),
            "holding_matched_count": len(holding_matched),
            "matched_items": all_matched[:5],
        }
    else:
        for it in items:
            it["matched_mine"] = []
        mine_summary = {
            "logged_in": False,
            "tracked_count": 0,
            "matched_count": 0,
            "holding_matched_count": 0,
            "matched_items": [],
        }

    q_lower = (q or "").strip().lower()
    filtered: list[dict] = []
    for it in items:
        if category != "all" and it.get("category") != category:
            continue
        if important_only and it.get("importance") != "high":
            continue
        if mine_only and not it.get("matched_mine"):
            continue
        if before is not None and int(it.get("timestamp") or 0) >= before:
            continue
        if q_lower and not _matches_query(it, q_lower):
            continue
        filtered.append(it)

    has_more = len(filtered) > limit
    page_items = filtered[:limit]
    next_before = page_items[-1]["timestamp"] if has_more and page_items else None

    return {
        "items": page_items,
        "total": len(filtered),
        "has_more": has_more,
        "next_before": next_before,
        "sources": sources_status,
        "mine_summary": mine_summary,
        "fetched_at": datetime.now(tz=_SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S"),
    }


def generate_news_digest(
    scope: str = "all",
    user_id: int | None = None,
    force: bool = False,
) -> dict:
    """用 DeepSeek 提炼近期快讯要闻速览，按 (scope, user_id) 缓存 30 分钟。"""
    if scope not in ("all", "important", "mine"):
        return {"ok": False, "error": f"不支持的速览范围: {scope}"}
    if scope == "mine" and user_id is None:
        return {"ok": False, "error": "请先登录后生成「与我相关」速览"}

    feed = get_news_feed(
        source="all",
        category="all",
        important_only=(scope == "important"),
        user_id=user_id,
        mine_only=(scope == "mine"),
        limit=60,
    )
    candidates = feed.get("items") or []
    if scope == "all":
        high_items = [it for it in candidates if it.get("importance") == "high"][:25]
        high_ids = {it["id"] for it in high_items}
        normal_items = [it for it in candidates if it["id"] not in high_ids]
        selected = (high_items + normal_items)[:35]
    else:
        selected = candidates[:35]

    if not selected:
        return {"ok": False, "error": "当前暂无可用于生成速览的快讯"}

    fingerprint = "|".join(str(it.get("id") or "") for it in selected[:10])
    cache_key = (scope, int(user_id or 0))
    now = time.time()
    with _CACHE_LOCK:
        cached = _DIGEST_CACHE.get(cache_key)
        if cached:
            age = now - cached["ts"]
            if age < TTL_NEWS_DIGEST and (not force or (age < 60 and cached["fingerprint"] == fingerprint)):
                return {**cached["payload"], "cached": True}

    lines: list[str] = []
    for it in selected:
        hhmm = (it.get("published_at") or "")[11:16] or "--:--"
        imp_flag = "[要闻]" if it.get("importance") == "high" else ""
        title = (it.get("title") or "").strip()
        summary = (it.get("summary") or "").strip()[:140]
        body = f"{title}：{summary}" if title and title != summary else (title or summary)
        stock_str = "、".join(
            f"{s.get('name') or s['code']}({s['code']})"
            for s in (it.get("stocks") or [])[:4]
        )
        suffix = f" [关联股: {stock_str}]" if stock_str else ""
        lines.append(f"- [{hhmm}][{it.get('source_label', '')}]{imp_flag} {body}{suffix}")

    focus_hint = ""
    matched_items = (feed.get("mine_summary") or {}).get("matched_items") or []
    if user_id is not None and matched_items:
        hint_lines: list[str] = []
        for it in matched_items[:5]:
            hits = "、".join(
                f"{m['name']}({m['code']}-{'/'.join(m['relations'])})"
                for m in (it.get("matched_mine") or [])
            )
            headline = (it.get("title") or it.get("summary") or "")[:80]
            hint_lines.append(f"- {hits}：{headline}")
        focus_hint = "\n".join(hint_lines)

    try:
        digest_text = deepseek.news_digest("\n".join(lines), focus_hint=focus_hint)
    except deepseek.DeepSeekError as exc:
        return {"ok": False, "error": str(exc)}

    generated_at = datetime.now(tz=_SHANGHAI_TZ).strftime("%H:%M:%S")
    payload = {
        "ok": True,
        "digest": digest_text,
        "generated_at": generated_at,
        "news_count": len(selected),
        "cached": False,
        "scope": scope,
    }
    with _CACHE_LOCK:
        _DIGEST_CACHE[cache_key] = {
            "ts": time.time(),
            "fingerprint": fingerprint,
            "payload": payload,
        }
    return payload
