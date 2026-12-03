"""基金服务 — 东财基金上游封装 + 自选基金存储。

上游（全部 *.eastmoney.com，一律经 astock.em_get() 全局节流）：
  - fundcomapi  FundValuationLast  批量实时估值（2026-01 后老接口 fundgz 已死）
  - fundsuggest FundSearchAPI      名称/拼音/代码搜索
  - fundf10     F10 jjcc           季报前十大重仓股（HTML in JS）
  - fund        pingzhongdata      资产配置（JS 变量文件）
  - api.fund    f10/lsjz           历史净值
重仓股实时行情复用腾讯源（不节流）：astock.tencent_quote。

数据层约定（spec/backend/quality-guidelines.md）：函数绝不 raise，失败返回
空结构；ttl_cache 无法拒绝写入，所以估值用 last-good 守卫、慢变数据用
手写缓存只在非空结果时写入，空结果留给下一次请求重试。
"""
from __future__ import annotations

import json
import re
import time
from io import StringIO

import pandas as pd

from cache import ttl_cache
from config import TTL_BOARD
from services import astock
from services.db import get_conn as _conn

# 慢变数据缓存：季报重仓股 / 资产配置 / 历史净值（12h），搜索 5 分钟。
TTL_SLOW = 12 * 3600
TTL_SEARCH = 300

_VALUATION_URL = "https://fundcomapi.eastmoney.com/mm/newCore/FundValuationLast"
_VALUATION_FIELDS = "FCODE,SHORTNAME,GSZZL,GZTIME,GSZ,NAV,PDATE"
_SEARCH_URL = "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx"
_JJCC_URL = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx"
_PINGZHONG_URL = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
_LSJZ_URL = "https://api.fund.eastmoney.com/f10/lsjz"

_H5_REFERER = "https://h5.1234567.com.cn/"
_F10_REFERER = "https://fundf10.eastmoney.com/"

# 手写缓存（key → (写入时间, 值)）。只在拿到非空结果时写入（spec 红线），
# 这样被限流 / 传输错误产生的空结果不会把页面钉死一整个 TTL 窗口。
_CACHE: dict = {}
# 估值 last-good 守卫：按 codes 元组整体替换，绝不逐字段改
# （ttl_cache 在锁外求值，并发请求可能同时跑到这里）。
_LAST_GOOD_VALUATIONS: dict = {}


def _fund_code(code) -> str:
    """基金代码 → 纯 6 位数字。"""
    return astock.normalize_code(code or "")


def _cell_code(raw) -> str:
    """重仓股代码单元格 → A 股 6 位数字或美股代码（AAPL）。

    pandas 会把 000333 读成 int 333（前导零丢失），深市代码必须补回，
    否则腾讯行情按错误代码查询返回空。QDII 季报的股票代码是字母代码
    （AAPL/MSFT），含字母时按美股 ticker 原样保留。"""
    text = str(raw).strip() if raw is not None else ""
    if text.lower() in {"", "nan", "none"}:
        return ""
    if re.search(r"[A-Za-z]", text):
        return re.sub(r"[^A-Za-z0-9.]", "", text).upper()
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    digits = re.sub(r"\D", "", text)
    if not digits:
        return ""
    return digits.zfill(6) if len(digits) <= 6 else digits[:6]


def _num(raw) -> float | None:
    """单元格 → float。空 / NaN / 带千分位逗号 / 带 % 都容错。"""
    if raw is None:
        return None
    text = str(raw).strip().replace(",", "").rstrip("%")
    if not text or text in {"nan", "None", "--", "-"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


# ── 纯解析函数（喂 fixture 单测，见 tests/test_fund_service.py）──────────

def _parse_valuation(payload: dict) -> dict:
    """FundValuationLast JSON → {FCODE: {...}}。

    ⚠️ 部分主动型基金 GSZ/GSZZL/GZTIME 全 null（如 110022），null ≠ 基金
    不存在，必须原样保留 None 交给路由层降级。
    """
    items = payload.get("data") or []
    out: dict = {}
    for it in items:
        code = str(it.get("FCODE") or "").strip()
        if not code:
            continue
        out[code] = {
            "code": code,
            "name": it.get("SHORTNAME") or "",
            "gsz": it.get("GSZ"),          # 盘中估值
            "gszzl": it.get("GSZZL"),      # 估值涨跌幅 %
            "gztime": it.get("GZTIME"),    # 估值时间 YYYY-MM-DD HH:MM
            "nav": it.get("NAV"),          # 上期单位净值
            "pdate": it.get("PDATE"),      # 净值日期
        }
    return out


def _parse_search(payload: dict) -> list:
    """FundSearchAPI JSON → 精简列表。CATEGORY!=700（非基金类目）过滤。"""
    out = []
    for it in payload.get("Datas") or []:
        if str(it.get("CATEGORY")) != "700":
            continue
        base = it.get("FundBaseInfo") or {}
        code = str(it.get("CODE") or "").strip()
        if not code:
            continue
        out.append({
            "code": code,
            "name": it.get("NAME") or base.get("SHORTNAME") or "",
            "pinyin": (it.get("JP") or "").lower(),
            "fund_type": base.get("FTYPE") or "",
            "company": base.get("JJGS") or "",
            "nav": base.get("DWJZ"),
            "nav_date": base.get("FSRQ") or "",
        })
    return out


def _parse_jjcc_html(text: str) -> dict:
    """F10 jjcc（HTML in JS）→ 最新季报前十大重仓股。

    响应形如 `var apidata={ content:"<div>...<table>...", arryear:[...] }`，
    content 里每年一个表格，第一个就是最新报告期。价格 / 涨跌幅两列官方
    页面是前端异步填的（span data-id），后端留空，由路由层拿代码走腾讯源补。
    """
    m = re.search(r'content:"(.*)",\s*arryear', text, re.S)
    if not m:
        return {}
    content = m.group(1)
    # 部分海外持仓在 F10 里是 <span data-texch>（没有行情链接），带链接的
    # 持仓才有 quote.eastmoney.com/unify/r/<market>.<code>。保留市场标记，
    # 后续只对 A 股/美股拉腾讯行情，避免把 SK海力士 000660 误当成深市
    # A 股。
    link_markets: dict[str, str] = {}
    for market, raw_code in re.findall(
        r"quote\.eastmoney\.com/unify/r/(\d+)\.([A-Za-z0-9.]+)", content
    ):
        normalized = _cell_code(raw_code)
        if normalized:
            link_markets.setdefault(normalized, market)
    date_hits = re.findall(r"截止至：<font class='px12'>([\d-]+)</font>", content)
    report_date = date_hits[0] if date_hits else ""
    label = re.search(r"(\d{4})年(\d)季度股票投资明细", content)

    try:
        tables = pd.read_html(StringIO(content))
    except Exception:
        return {}
    for df in tables:
        # 表头 th 里有 <br/>，pandas 读出的列名可能带换行，统一压平再模糊匹配
        cols = {re.sub(r"\s", "", str(c)): c for c in df.columns}
        code_col = next((v for k, v in cols.items() if "股票代码" in k), None)
        if code_col is None:
            continue
        name_col = next((v for k, v in cols.items() if "股票名称" in k), None)
        ratio_col = next((v for k, v in cols.items() if "占净值" in k), None)
        shares_col = next((v for k, v in cols.items() if "持股数" in k), None)
        mv_col = next((v for k, v in cols.items() if "持仓市值" in k), None)
        stocks = []
        for _, row in df.iterrows():
            code = _cell_code(row.get(code_col))
            if not code:
                continue
            market = link_markets.get(code, "")
            quoteable = market in ("0", "1", "105", "106", "107")
            stocks.append({
                "code": code,
                "name": str(row.get(name_col) or "").strip(),
                "ratio": _num(row.get(ratio_col)),      # 占净值比例 %
                "shares_wan": _num(row.get(shares_col)),  # 持股数（万股）
                "mv_wan": _num(row.get(mv_col)),          # 持仓市值（万元）
                "market": market,
                "is_a_share": market in ("0", "1"),
                "quoteable": quoteable,
            })
        if stocks:
            return {
                "report_date": report_date,
                "report_label": f"{label.group(1)}年{label.group(2)}季度" if label else "",
                "stocks": stocks,
            }
    return {}


def _parse_pingzhong(js_text: str) -> dict:
    """pingzhongdata JS → 最新报告期资产配置（股票/债券/现金占净值 %）。

    实测格式（2026-08-20）：
      var Data_assetAllocation = {"series":[{"name":"股票占净比",
        "data":[92.52,...]}, {"name":"债券占净比",...}, {"name":"现金占净比",...},
        {"name":"净资产","type":"line","yAxis":1,...}],
        "categories":["2025-09-30",...,"2026-06-30"]};
    各 series 的 data 与 categories 等长，取末位即最新报告期。
    """
    m = re.search(r"var\s+Data_assetAllocation\s*=\s*(\{.*?\})\s*;", js_text, re.S)
    if not m:
        return {}
    try:
        obj = json.loads(m.group(1))
    except ValueError:
        return {}
    categories = obj.get("categories") or []
    out = {"report_date": categories[-1] if categories else "",
           "stock": None, "bond": None, "cash": None}
    for series in obj.get("series") or []:
        data = series.get("data") or []
        if not data:
            continue
        value = _num(data[-1])
        name = str(series.get("name") or "")
        if name.startswith("股票"):
            out["stock"] = value
        elif name.startswith("债券"):
            out["bond"] = value
        elif name.startswith("现金"):
            out["cash"] = value
    return out


def _parse_lsjz(payload: dict) -> list:
    """f10/lsjz JSON → 历史净值行（上游顺序：日期倒序，最新在前）。"""
    rows = []
    for it in (payload.get("Data") or {}).get("LSJZList") or []:
        date = str(it.get("FSRQ") or "")[:10]
        if not date:
            continue
        rows.append({
            "date": date,
            "nav": _num(it.get("DWJZ")),
            "acc_nav": _num(it.get("LJJZ")),
            "change_pct": _num(it.get("JZZZL")),
        })
    return rows


# ── 手写 TTL 缓存：只在非空结果时写入，空结果留给下次重试 ────────────────

def _cached_fetch(key, ttl: float, fetch):
    hit = _CACHE.get(key)
    now = time.time()
    if hit is not None and now - hit[0] < ttl:
        return hit[1]
    value = fetch()
    if value:
        _CACHE[key] = (now, value)
    return value


# ── 上游封装（绝不 raise）────────────────────────────────────────────

def search_funds(key: str, limit: int = 8) -> list:
    """基金搜索：汉字 / 拼音 / 代码模糊匹配。用户手动触发，无轮询压力。"""
    key = (key or "").strip()
    if not key:
        return []

    def fetch():
        try:
            r = astock.em_get(
                _SEARCH_URL,
                params={"m": "1", "key": key, "pageindex": "0",
                        "pagesize": "20", "callback": ""},
                headers={"User-Agent": astock.UA,
                         "Referer": "https://fund.eastmoney.com/"},
                timeout=15,
            )
            return _parse_search(r.json())
        except Exception:
            return []

    return _cached_fetch(("search", key), TTL_SEARCH, fetch)[:limit]


@ttl_cache(TTL_BOARD)
def _fetch_valuations(codes_key: tuple) -> dict:
    """批量实时估值（一次调用覆盖自选全部基金）。TTL 30s < 前端 60s 轮询。

    last-good 守卫：上游空 / 异常时返回上一次的好数据，保证写进 ttl_cache
    的值始终非空（routers/limitup.py 的同款坑）。
    """
    payload = {}
    try:
        r = astock.em_get(
            _VALUATION_URL,
            params={"FCODES": ",".join(codes_key), "FIELDS": _VALUATION_FIELDS},
            headers={"User-Agent": astock.UA, "Referer": _H5_REFERER},
            timeout=15,
        )
        payload = _parse_valuation(r.json())
    except Exception:
        payload = {}
    if not payload:
        good = _LAST_GOOD_VALUATIONS.get(codes_key)
        return dict(good) if good else {}
    _LAST_GOOD_VALUATIONS[codes_key] = payload
    return payload


def fund_valuations(codes) -> dict:
    """{code: 估值信息}。codes 归一成排序元组，保证 ttl_cache 键稳定。"""
    key = tuple(sorted({_fund_code(c) for c in codes if _fund_code(c)}))
    if not key:
        return {}
    return _fetch_valuations(key)


def fund_stock_holdings(code: str) -> dict:
    """季报前十大重仓股（TTL 12h）。返回 {} 表示暂无数据；详情页打开即预热缓存。"""
    code = _fund_code(code)
    if not code:
        return {}

    def fetch():
        try:
            r = astock.em_get(
                _JJCC_URL,
                params={"type": "jjcc", "code": code, "topline": "10"},
                headers={"User-Agent": astock.UA, "Referer": _F10_REFERER},
                timeout=15,
            )
            return _parse_jjcc_html(r.text)
        except Exception:
            return {}

    return _cached_fetch(("jjcc", code), TTL_SLOW, fetch)


def cached_stock_holdings(code: str) -> dict:
    """只读重仓股缓存，不触发上游请求。

    /api/fund/list 是轮询端点：无估值基金的加权估算只在缓存已热（用户开过
    详情页）时进行，冷启动不主动补抓，避免 N 只主动基金 × 60s 轮询把
    em_get 的全局 2.5s 节流打满（design.md 取舍 3）。
    """
    hit = _CACHE.get(("jjcc", _fund_code(code)))
    if hit is not None and time.time() - hit[0] < TTL_SLOW:
        return hit[1]
    return {}


def fund_asset_allocation(code: str) -> dict:
    """资产配置（股票/债券/现金占净值 %，TTL 12h）。"""
    code = _fund_code(code)
    if not code:
        return {}

    def fetch():
        try:
            r = astock.em_get(
                _PINGZHONG_URL.format(code=code),
                headers={"User-Agent": astock.UA,
                         "Referer": "https://fund.eastmoney.com/"},
                timeout=20,
            )
            return _parse_pingzhong(r.text)
        except Exception:
            return {}

    return _cached_fetch(("alloc", code), TTL_SLOW, fetch)


def fund_nav_history(code: str, days: int = 30) -> list:
    """近 N 日历史净值（单位净值 / 累计净值 / 日增长率，TTL 12h）。"""
    code = _fund_code(code)
    if not code:
        return []

    def fetch():
        try:
            r = astock.em_get(
                _LSJZ_URL,
                params={"fundCode": code, "pageIndex": "1",
                        "pageSize": str(max(1, min(days, 120)))},
                headers={"User-Agent": astock.UA, "Referer": _F10_REFERER},
                timeout=15,
            )
            return _parse_lsjz(r.json())
        except Exception:
            return []

    return _cached_fetch(("nav", code, days), TTL_SLOW, fetch)


# ── 自选基金存储（照 services/portfolio.py 模式，user_id 隔离）──────────

def init_db() -> None:
    with _conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS fund_holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                amount REAL NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, code)
            )"""
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(fund_holdings)").fetchall()}
        if "amount" not in cols:
            conn.execute("ALTER TABLE fund_holdings ADD COLUMN amount REAL NOT NULL DEFAULT 0")


def list_fund_holdings(user_id: int) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, code, name, amount, created_at, updated_at "
            "FROM fund_holdings WHERE user_id=? ORDER BY id",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_fund_holding(user_id: int, code: str) -> dict | None:
    code = _fund_code(code)
    with _conn() as conn:
        row = conn.execute(
            "SELECT id, code, name, amount FROM fund_holdings "
            "WHERE user_id=? AND code=? LIMIT 1",
            (user_id, code),
        ).fetchone()
    return dict(row) if row else None


def add_fund_holding(user_id: int, code: str, name: str = "", amount: float = 0) -> int:
    with _conn() as conn:
        cur = conn.execute(
            "INSERT INTO fund_holdings (user_id, code, name, amount, updated_at) "
            "VALUES (?,?,?,?, datetime('now'))",
            (user_id, _fund_code(code), name, amount),
        )
        return cur.lastrowid


def update_fund_amount(user_id: int, hid: int, amount: float) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE fund_holdings SET amount=?, updated_at=datetime('now') "
            "WHERE id=? AND user_id=?",
            (amount, hid, user_id),
        )


def remove_fund_holding(user_id: int, hid: int) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM fund_holdings WHERE id=? AND user_id=?", (hid, user_id))
