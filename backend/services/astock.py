"""A股数据服务 — 移植自 a-stock-data SKILL.md (V3.3.0) 的验证函数。

数据源优先级：mootdx(通达信 TCP, 不封IP) / 腾讯(HTTP, 不封IP) 优先；
东财仅用于其独有数据，且所有请求经 em_get() 串行限流 + Keep-Alive 会话，防单 IP 被封。

所有函数对网络异常做了容错，返回空结构而非抛出，避免单个数据源拖垮整页。
"""
from __future__ import annotations

import json
import math
import random
import re
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta
from io import StringIO
from urllib.parse import urlparse

import pandas as pd
import requests

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


# ─────────────────────────────────────────────────────────────────────────
# 代码归一化 / 市场前缀
# ─────────────────────────────────────────────────────────────────────────
def normalize_code(code: str) -> str:
    """各种输入格式 → 纯 6 位数字。支持 SH688017 / 688017.SH / sz000001 等。"""
    c = str(code).strip().upper()
    c = c.replace("SH", "").replace("SZ", "").replace("BJ", "")
    c = c.replace(".", "")
    digits = re.sub(r"\D", "", c)
    return digits[:6]


def get_prefix(code: str) -> str:
    """6 位代码 → 腾讯市场前缀。

    5xxxxx 是沪市场内基金（ETF/LOF），必须在 6/9 之外单独归入 sh；
    92xxxx 是北交所新代码，必须在 9 之前归入 bj，否则会被拼成 sh920xxx。
    """
    code = normalize_code(code)
    if code.startswith(("4", "8", "92")):
        return "bj"
    if code.startswith(("5", "6", "9")):
        return "sh"
    return "sz"


def secid(code: str) -> str:
    """东财 secid：1.沪（含 5xxxxx 场内基金） / 0.深/京。"""
    return f"1.{code}" if get_prefix(code) == "sh" else f"0.{code}"


def is_fund_code(code: str) -> bool:
    """是否为沪深场内基金代码。

    沪市 5xxxxx（ETF/LOF），深市 15/16/18xxxx（ETF/LOF/封闭式基金）。
    这些代码在腾讯、东财都按场内证券报价，盯盘、K 线、资金流与个股同源。
    """
    code = normalize_code(code)
    return len(code) == 6 and (
        code.startswith("5") or code.startswith(("15", "16", "18"))
    )


# ─────────────────────────────────────────────────────────────────────────
# mootdx 客户端（规避 0.11.x BESTIP 空串 bug；海外/连不通时快速失败）
# ─────────────────────────────────────────────────────────────────────────
_TDX_SERVERS = [
    ("119.97.185.59", 7709), ("124.70.133.119", 7709), ("116.205.183.150", 7709),
    ("123.60.73.44", 7709), ("116.205.163.254", 7709), ("121.36.225.169", 7709),
    ("123.60.70.228", 7709), ("124.71.9.153", 7709), ("110.41.147.114", 7709),
    ("124.71.187.122", 7709),
]


def _probe(ip: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except Exception:
        return False


_tdx_singleton = [None]


def tdx_client(market: str = "std"):
    """创建 mootdx 客户端（带兜底）。返回 None 表示全部不可达（如海外网络）。"""
    if _tdx_singleton[0] is not None:
        return _tdx_singleton[0]
    try:
        from mootdx.quotes import Quotes
    except Exception:
        return None
    for ip, port in _TDX_SERVERS:
        if _probe(ip, port):
            try:
                _tdx_singleton[0] = Quotes.factory(market=market, server=(ip, port))
                return _tdx_singleton[0]
            except Exception:
                continue
    try:
        _tdx_singleton[0] = Quotes.factory(market=market, bestip=True)
        return _tdx_singleton[0]
    except Exception:
        return None


# ─────────────────────────────────────────────────────────────────────────
# 东财防封：统一节流入口 em_get + 数据中心查询
# ─────────────────────────────────────────────────────────────────────────
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

EM_SESSION = requests.Session()
EM_SESSION.headers.update({"User-Agent": UA})
try:
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    _em_adapter = HTTPAdapter(max_retries=Retry(
        total=3, connect=3, backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504], allowed_methods=["GET"]))
    EM_SESSION.mount("https://", _em_adapter)
    EM_SESSION.mount("http://", _em_adapter)
except Exception:
    pass

# 东财防封节流：同一主机内严格串行（SKILL.md 默认 1.0s/次），不同主机
# （datacenter-web / push2 / push2his / reportapi ...）各自排队、彼此并行，
# 再由全局闸门把跨主机合计频率压到 QPS≈3（社区实测 >5 QPS 才高危，留有余量）。
# 实现是"锁内预约发出时刻、锁外 sleep"，因此并发调用 em_get 时同主机仍然
# 严格保持间隔，跨主机则真正并行。
EM_MIN_INTERVAL = 1.0
EM_GLOBAL_MIN_INTERVAL = 0.34
_em_throttle_lock = threading.Lock()
_em_last_by_host: dict[str, float] = {}
_em_last_global = 0.0


def em_get(url, params=None, headers=None, timeout=15, **kwargs):
    """东财统一请求入口：按主机节流 + 全局 QPS 兜底 + 复用 session + 默认 UA。"""
    global _em_last_global
    host = urlparse(url).netloc
    with _em_throttle_lock:
        now = time.time()
        slot = max(
            now,
            _em_last_by_host.get(host, 0.0) + EM_MIN_INTERVAL,
            _em_last_global + EM_GLOBAL_MIN_INTERVAL,
        ) + random.uniform(0.05, 0.2)
        _em_last_by_host[host] = slot
        _em_last_global = slot
    wait = slot - time.time()
    if wait > 0:
        time.sleep(wait)
    return EM_SESSION.get(url, params=params, headers=headers, timeout=timeout, **kwargs)


def eastmoney_datacenter(report_name, columns="ALL", filter_str="",
                         page_size=50, sort_columns="", sort_types="-1") -> list:
    params = {
        "reportName": report_name, "columns": columns,
        "filter": filter_str, "pageNumber": "1", "pageSize": str(page_size),
        "sortColumns": sort_columns, "sortTypes": sort_types,
        "source": "WEB", "client": "WEB",
    }
    try:
        r = em_get(DATACENTER_URL, params=params, timeout=15)
        d = r.json()
    except Exception:
        return []
    if d.get("result") and d["result"].get("data"):
        return d["result"]["data"]
    return []


# ─────────────────────────────────────────────────────────────────────────
# Layer 1 行情层
# ─────────────────────────────────────────────────────────────────────────
_QUOTE_CACHE_TTL = 4.0
_QUOTE_CACHE_MAX = 3000
_QUOTE_CACHE: dict[str, tuple[float, dict]] = {}
_QUOTE_CACHE_LOCK = threading.Lock()


def clear_quote_cache() -> None:
    with _QUOTE_CACHE_LOCK:
        _QUOTE_CACHE.clear()


def _parse_tencent_quote_payload(data: str) -> dict:
    result = {}
    for line in data.strip().split(";"):
        if not line.strip() or "=" not in line or '"' not in line:
            continue
        key = line.split("=")[0].split("_")[-1]
        vals = line.split('"')[1].split("~")
        if len(vals) < 53:
            continue
        code = key[2:]

        def f(i):
            try:
                return float(vals[i]) if vals[i] else 0.0
            except (ValueError, IndexError):
                return 0.0

        # 五档盘口：买一~买五 = vals[9..18]，卖一~卖五 = vals[19..28]
        # （价、量交替；量单位为「手」=100股）
        bids = [{"price": f(9 + i * 2), "vol": f(10 + i * 2)} for i in range(5)]
        asks = [{"price": f(19 + i * 2), "vol": f(20 + i * 2)} for i in range(5)]
        result[code] = {
            "name": vals[1], "price": f(3), "last_close": f(4), "open": f(5),
            "volume_hand": f(6), "quote_time": vals[30] if len(vals) > 30 else "",
            "bids": bids, "asks": asks,
            "change_amt": f(31), "change_pct": f(32), "high": f(33), "low": f(34),
            "amount_wan": f(37), "turnover_pct": f(38), "pe_ttm": f(39),
            "amplitude_pct": f(43), "mcap_yi": f(44), "float_mcap_yi": f(45),
            "pb": f(46), "limit_up": f(47), "limit_down": f(48),
            "vol_ratio": f(49), "pe_static": f(52),
            # 场内基金专用：ETF 的 IOPV / 溢折价 / 单位净值在 77/78/81 列，
            # 个股同位置为空，前端只在基金详情里使用。
            "instrument_type": vals[61].strip() if len(vals) > 61 else "",
            "iopv": f(78), "premium_pct": f(77), "nav": f(81),
        }
    return result


def tencent_quote(codes: list[str]) -> dict:
    """腾讯财经批量实时行情（不封IP，带 4s 单股共享缓存）。返回 {code: {...}}。"""
    norm_codes: list[str] = []
    seen: set[str] = set()
    for c in codes:
        nc = normalize_code(c)
        if nc and nc not in seen:
            seen.add(nc)
            norm_codes.append(nc)
    if not norm_codes:
        return {}

    now = time.time()
    out: dict[str, dict] = {}
    missing: list[str] = []
    with _QUOTE_CACHE_LOCK:
        for nc in norm_codes:
            hit = _QUOTE_CACHE.get(nc)
            if hit and (now - hit[0]) < _QUOTE_CACHE_TTL:
                out[nc] = hit[1]
            else:
                missing.append(nc)

    if missing:
        fetched: dict[str, dict] = {}
        for i in range(0, len(missing), 40):
            chunk = missing[i:i + 40]
            prefixed = [get_prefix(c) + c for c in chunk]
            url = "https://qt.gtimg.cn/q=" + ",".join(prefixed)
            try:
                r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                r.encoding = "gbk"
                fetched.update(_parse_tencent_quote_payload(r.text))
            except Exception:
                continue
        if fetched:
            write_ts = time.time()
            with _QUOTE_CACHE_LOCK:
                if len(_QUOTE_CACHE) > _QUOTE_CACHE_MAX:
                    expired = [k for k, (ts, _) in _QUOTE_CACHE.items() if write_ts - ts >= _QUOTE_CACHE_TTL]
                    for k in expired:
                        _QUOTE_CACHE.pop(k, None)
                    if len(_QUOTE_CACHE) > _QUOTE_CACHE_MAX:
                        _QUOTE_CACHE.clear()
                for code, payload in fetched.items():
                    if payload:
                        _QUOTE_CACHE[code] = (write_ts, payload)
            out.update(fetched)
    return out


def tencent_us_index(symbols: list[str]) -> dict:
    """腾讯美股指数行情（usNDX / usDJI / usINX，不限流）。返回 {symbol: {...}}。

    usNDX 等符号大小写敏感（小写 usndx 返回 none_match），必须原样拼 URL；
    返回 key 统一小写，调用方用 ``.lower()`` 查表。
    """
    syms = []
    for x in symbols:
        s = str(x).strip()
        if s.lower().startswith("us") and s not in syms:
            syms.append(s)
    if not syms:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(syms)
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=10)
        r.encoding = "gbk"
        data = r.text
    except Exception:
        return {}

    out = {}
    for line in data.strip().split(";"):
        if not line.strip() or "=" not in line or '"' not in line:
            continue
        symbol = line.split("=")[0].split("_")[-1].lower()
        vals = line.split('"')[1].split("~")
        if len(vals) < 33:
            continue

        def f(i):
            try:
                return float(vals[i]) if vals[i] else 0.0
            except (ValueError, IndexError):
                return 0.0

        out[symbol] = {
            "name": vals[1], "price": f(3), "quote_time": vals[30],
            "change_amt": f(31), "change_pct": f(32),
        }
    return out


def tencent_us_stock(symbols: list[str]) -> dict:
    """腾讯美股个股行情（AAPL → usAAPL，不限流）。返回 {裸ticker: {...}}。

    报文字段布局与 A 股一致（[1]名称 [3]价 [30]美东时间 [31]涨跌
    [32]涨跌幅），[2] 形如 ``AAPL.OQ``，key 去掉交易所后缀。
    """
    tickers = []
    for x in symbols:
        t = re.sub(r"[^A-Za-z0-9.]", "", str(x or "")).upper()
        if t and t not in tickers:
            tickers.append(t)
    if not tickers:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join("us" + t for t in tickers)
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=10)
        r.encoding = "gbk"
        data = r.text
    except Exception:
        return {}

    out = {}
    for line in data.strip().split(";"):
        if not line.strip() or "=" not in line or '"' not in line:
            continue
        vals = line.split('"')[1].split("~")
        if len(vals) < 33 or not vals[2]:
            continue

        def f(i):
            try:
                return float(vals[i]) if vals[i] else 0.0
            except (ValueError, IndexError):
                return 0.0

        ticker = vals[2].split(".")[0].upper()
        out[ticker] = {
            "name": vals[1], "price": f(3), "last_close": f(4),
            "quote_time": vals[30],
            "change_amt": f(31), "change_pct": f(32),
        }
    return out


def mixed_quote(codes: list[str]) -> dict:
    """A 股 6 位代码走 tencent_quote，其余（美股 ticker）走 tencent_us_stock。

    基金重仓股 A 股 / 美股混排时的统一取数入口，两类都按裸代码 key。
    """
    cn, us = [], []
    for c in codes:
        (cn if re.fullmatch(r"\d{6}", str(c)) else us).append(c)
    out = {}
    if cn:
        out.update(tencent_quote(cn))
    if us:
        out.update(tencent_us_stock(us))
    return out


def tencent_intraday_minutes(code: str) -> dict:
    """腾讯单股当日分钟价格，返回 ``{date, points}``；失败返回空结构。"""
    code = normalize_code(code)
    if len(code) != 6:
        return {}
    symbol = f"{get_prefix(code)}{code}"
    url = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
    try:
        response = requests.get(
            url,
            params={"code": symbol},
            headers={"User-Agent": UA, "Referer": "https://stockapp.finance.qq.com/"},
            timeout=10,
        )
        node = (response.json().get("data") or {}).get(symbol) or {}
    except Exception:
        return {}

    data_node = node.get("data") or {}
    raw_date = str(data_node.get("date") or "").strip()
    if re.fullmatch(r"\d{8}", raw_date):
        trade_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        trade_date = raw_date
    else:
        trade_date = ""

    points = []
    for raw in data_node.get("data") or []:
        parts = str(raw).split()
        if len(parts) < 2 or not re.fullmatch(r"\d{4}", parts[0]):
            continue
        try:
            price = float(parts[1])
        except (TypeError, ValueError):
            continue
        points.append({"time": f"{parts[0][:2]}:{parts[0][2:]}", "price": price})
    if not trade_date or not points:
        return {}
    return {"date": trade_date, "points": points}


def tencent_intraday_detail(code: str) -> dict:
    """腾讯单股当日分时明细：``{date, prev_close, points:[{time,price,vol,avg}]}``。

    原始每行为「HHMM price cum_volume cum_amount」；vol 取分钟增量，
    avg 取累计额/累计量的分时均价（VWAP），prev_close 取 qt 节点第 5 列。
    tencent_intraday_minutes 的增强版；后者被 sector_flow 复用，保持不动。
    失败返回空结构。
    """
    code = normalize_code(code)
    if len(code) != 6:
        return {}
    symbol = f"{get_prefix(code)}{code}"
    url = "https://web.ifzq.gtimg.cn/appstock/app/minute/query"
    try:
        response = requests.get(
            url,
            params={"code": symbol},
            headers={"User-Agent": UA, "Referer": "https://stockapp.finance.qq.com/"},
            timeout=10,
        )
        node = (response.json().get("data") or {}).get(symbol) or {}
    except Exception:
        return {}

    data_node = node.get("data") or {}
    raw_date = str(data_node.get("date") or "").strip()
    trade_date = ""
    if re.fullmatch(r"\d{8}", raw_date):
        trade_date = f"{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:]}"
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        trade_date = raw_date

    qt = node.get("qt") or {}
    qt_row = qt.get(symbol) if isinstance(qt, dict) else None
    prev_close = 0.0
    if isinstance(qt_row, list) and len(qt_row) > 4:
        try:
            prev_close = float(qt_row[4] or 0)
        except (TypeError, ValueError):
            prev_close = 0.0

    points = []
    last_cum_vol = 0.0
    for raw in data_node.get("data") or []:
        parts = str(raw).split()
        if len(parts) < 2 or not re.fullmatch(r"\d{4}", parts[0]):
            continue
        try:
            price = float(parts[1])
            cum_vol = float(parts[2]) if len(parts) > 2 else 0.0
            cum_amt = float(parts[3]) if len(parts) > 3 else 0.0
        except (TypeError, ValueError):
            continue
        vol = max(cum_vol - last_cum_vol, 0.0)
        last_cum_vol = max(cum_vol, last_cum_vol)
        # cum_vol 单位是手、cum_amt 是元：均价 = 额 / (量×100 股)
        avg = (cum_amt / (cum_vol * 100)) if cum_vol > 0 else price
        points.append({"time": f"{parts[0][:2]}:{parts[0][2:]}",
                       "price": price, "vol": round(vol), "avg": round(avg, 3)})
    if not trade_date or not points:
        return {}
    return {"date": trade_date, "prev_close": prev_close, "points": points}


def eastmoney_intraday_history(code: str, date: str, ndays: int = 5) -> dict:
    """东财 trends2 历史分时：取近 ndays 日分钟线后过滤指定日期。

    每点格式「datetime,开,现价,高,低,累计量,累计额,均价」；vol 取分钟增量、
    avg 直接用第 8 列（上游已算好 VWAP）、prev_close 由调用方按昨收传入或置 0。
    返回 {date, prev_close, points:[{time,price,vol,avg}]}；日期不在窗口内返回空。
    失败返回空结构（不抛异常，调用方降级）。
    """
    code = normalize_code(code)
    if len(code) != 6 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        return {}
    url = "https://push2his.eastmoney.com/api/qt/stock/trends2/get"
    params = {
        "secid": secid(code), "ndays": str(max(ndays, 2)),
        "fields1": "f1,f2,f3,f7,f8", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "iscr": "0",
    }
    try:
        r = em_get(url, params=params, headers={"Referer": "https://quote.eastmoney.com/"}, timeout=15)
        data = r.json().get("data") or {}
    except Exception:
        return {}
    points = []
    last_cum = 0.0
    for raw in data.get("trends") or []:
        parts = str(raw).split(",")
        if len(parts) < 8 or not parts[0].startswith(date):
            continue
        try:
            price = float(parts[2])
            cum_vol = float(parts[5])
            avg = float(parts[7])
        except (TypeError, ValueError):
            continue
        vol = max(cum_vol - last_cum, 0.0)
        last_cum = max(cum_vol, last_cum)
        points.append({"time": parts[0][11:16], "price": price,
                       "vol": round(vol), "avg": round(avg, 3)})
    if not points:
        return {}
    return {"date": date, "prev_close": 0.0, "points": points}


def tencent_index_quote(symbols: list[str]) -> dict:
    """腾讯财经指数行情。symbols 必须自带市场前缀（如 sh000001）。

    不能直接复用 tencent_quote：它用 get_prefix() 从代码首位推市场，而上证指数
    000001 首位是 0 会被判成深市（撞上平安银行 sz000001）。指数报文字段布局与
    个股一致，所以这里只重复最小的解析逻辑。返回 {纯代码: {...}}。
    """
    if not symbols:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(symbols)
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        r.encoding = "gbk"
        data = r.text
    except Exception:
        return {}

    result = {}
    for line in data.strip().split(";"):
        if not line.strip() or "=" not in line or '"' not in line:
            continue
        vals = line.split('"')[1].split("~")
        if len(vals) < 53:
            continue

        def f(i, _vals=vals):
            try:
                return float(_vals[i]) if _vals[i] else 0.0
            except (ValueError, IndexError):
                return 0.0

        result[vals[2]] = {
            "code": vals[2], "name": vals[1], "price": f(3), "last_close": f(4),
            "change_amt": f(31), "change_pct": f(32),
        }
    return result


def baidu_kline_with_ma(code: str, start_time: str = "") -> dict:
    """百度股市通日K — 自带 ma5/ma10/ma20。返回 {keys, rows:[dict...]}。"""
    code = normalize_code(code)
    url = "https://finance.pae.baidu.com/selfselect/getstockquotation"
    params = {
        "all": "1", "isIndex": "false", "isBk": "false", "isBlock": "false",
        "isFutures": "false", "isStock": "true", "newFormat": "1",
        "group": "quotation_kline_ab", "finClientType": "pc",
        "code": code, "start_time": start_time, "ktype": "1",
    }
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/vnd.finance-web.v1+json",
        "Origin": "https://gushitong.baidu.com",
        "Referer": "https://gushitong.baidu.com/",
    }
    try:
        r = requests.get(url, params=params, headers=headers, timeout=10)
        d = r.json()
    except Exception:
        return {"keys": [], "rows": []}
    # 百度对部分代码返回 Result 为 list（无行情/未匹配），需容错
    result = d.get("Result")
    if not isinstance(result, dict):
        return {"keys": [], "rows": []}
    md = result.get("newMarketData")
    if not isinstance(md, dict):
        return {"keys": [], "rows": []}
    keys = md.get("keys", [])
    raw_rows = [row for row in (md.get("marketData") or "").split(";") if row]
    rows = []
    for row in raw_rows:
        parts = row.split(",")
        if len(parts) == len(keys):
            rows.append(dict(zip(keys, parts)))
    return {"keys": keys, "rows": rows}


def tencent_kline_with_ma(code: str, limit: int = 320, adjust: str = "qfq") -> dict:
    """Tencent daily K-line with locally calculated MA values.

    ``adjust=""`` requests unadjusted prices, which is required when validating
    report levels against the original T-day open/low. The default stays qfq
    for chart and indicator compatibility.

    场内基金没有复权概念，腾讯在前复权接口里用 ``day`` 而不是 ``qfqday``
    返回；主域被 WAF 拦截时再走 proxy.finance.qq.com 的同一接口兜底。
    """
    code = normalize_code(code)
    symbol = f"{get_prefix(code)}{code}"
    headers = {"User-Agent": UA, "Referer": "https://stockapp.finance.qq.com/"}

    def fetch(url: str, param: str) -> list:
        try:
            response = requests.get(
                url, params={"param": param}, headers=headers, timeout=10)
            node = (response.json().get("data") or {}).get(symbol) or {}
            return node.get(f"{adjust}day") or node.get("day") or []
        except Exception:
            return []

    if adjust:
        param = f"{symbol},day,,,{limit},{adjust}"
        raw_rows = fetch("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get", param)
        if not raw_rows:
            raw_rows = fetch(
                "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
                param,
            )
    else:
        # fqkline/get 已拒绝空复权参数（返回 bad params），不复权日K改走 kline 端点
        param = f"{symbol},day,,,{limit}"
        raw_rows = fetch(
            "https://web.ifzq.gtimg.cn/appstock/app/kline/kline", param)

    keys = [
        "time", "open", "close", "high", "low", "volume",
        "ma5avgprice", "ma10avgprice", "ma20avgprice",
    ]
    rows: list[dict[str, str]] = []
    closes: list[float] = []
    for raw in raw_rows:
        if not isinstance(raw, list) or len(raw) < 6:
            continue
        try:
            closes.append(float(raw[2]))
        except (TypeError, ValueError):
            continue
        row = {
            "time": str(raw[0]),
            "open": str(raw[1]),
            "close": str(raw[2]),
            "high": str(raw[3]),
            "low": str(raw[4]),
            "volume": str(raw[5]),
            "ma5avgprice": "",
            "ma10avgprice": "",
            "ma20avgprice": "",
        }
        for window in (5, 10, 20):
            if len(closes) >= window:
                row[f"ma{window}avgprice"] = f"{sum(closes[-window:]) / window:.4f}"
        rows.append(row)
    return {"keys": keys, "rows": rows}


def stock_kline_with_ma(code: str) -> dict:
    """Fast resilient K-line: Tencent qfq first, Baidu MA feed as fallback."""
    data = tencent_kline_with_ma(code)
    if data.get("rows"):
        return data
    return baidu_kline_with_ma(code)


# ─────────────────────────────────────────────────────────────────────────
# 股票搜索（代码 / 拼音首字母 / 中文名 模糊搜索）
# 数据源：巨潮全量股票表（含 code / zwjc中文简称 / pinyin首字母），覆盖沪深京。
# ─────────────────────────────────────────────────────────────────────────
_STOCK_LIST: list = []


def _load_stock_list() -> list:
    """加载并缓存全量 A 股清单 [{code, name, pinyin}]。"""
    global _STOCK_LIST
    if _STOCK_LIST:
        return _STOCK_LIST
    try:
        r = requests.get("http://www.cninfo.com.cn/new/data/szse_stock.json",
                         headers={"User-Agent": UA}, timeout=15)
        rows = r.json().get("stockList", []) or []
    except Exception:
        return []
    out = []
    for s in rows:
        code = s.get("code", "")
        if not code:
            continue
        out.append({
            "code": code,
            "name": s.get("zwjc", ""),
            "pinyin": (s.get("pinyin") or "").lower(),
        })
    _STOCK_LIST = out
    return out


def stock_directory() -> list:
    """全量 A 股名录，与搜索共用同一份缓存。"""
    return _load_stock_list()


def search_stocks(q: str, limit: int = 10) -> list:
    """按 代码 / 拼音首字母 / 中文名 模糊搜索，返回排序后的 [{code, name, pinyin}]。"""
    q = (q or "").strip().lower()
    if not q:
        return []
    stocks = _load_stock_list()
    if not stocks:
        return []
    is_digit = q.isdigit()
    scored = []
    for s in stocks:
        code, name, py = s["code"], s["name"], s["pinyin"]
        score = None
        if is_digit:
            if code == q:
                score = 0
            elif code.startswith(q):
                score = 1
            elif q in code:
                score = 4
        else:
            if py == q or name == q:
                score = 0
            elif py.startswith(q):
                score = 1
            elif name.startswith(q):
                score = 2
            elif q in name:
                score = 3
            elif q in py:
                score = 4
        if score is not None:
            scored.append((score, code, s))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [s for _, _, s in scored[:limit]]


_TENCENT_SEARCH_URL = "https://smartbox.gtimg.cn/s3/"
_INSTRUMENT_SEARCH_CACHE: dict[tuple[str, int], tuple[float, list]] = {}
_INSTRUMENT_SEARCH_TTL = 300.0


def _smartbox_payload(raw: str) -> str:
    """腾讯 smartbox 的 v_hint 是带 \\uXXXX 转义的 JS 字符串。"""
    match = re.search(r'v_hint="(.*)"', raw or "", re.S)
    if not match:
        return ""
    escaped = match.group(1)
    try:
        return json.loads(f'"{escaped}"')
    except Exception:
        return escaped


def _supported_instrument_type(code: str, typ: str) -> bool:
    """只收 A 股与沪深场内基金，排除港股/美股/场外基金/指数/债券。"""
    upper = (typ or "").upper()
    return (
        upper == "GP-A"
        or "ETF" in upper
        or upper == "LOF"
        or is_fund_code(code)
    )


def _search_tencent_instruments(q: str) -> list:
    """腾讯 smartbox 搜索：覆盖 A 股、ETF、LOF 的代码/名称/拼音。"""
    try:
        response = requests.get(
            _TENCENT_SEARCH_URL,
            params={"v": "2", "q": q, "t": "all"},
            headers={"User-Agent": UA},
            timeout=10,
        )
        response.encoding = "utf-8"
    except Exception:
        return []
    hits: list[dict] = []
    for item in _smartbox_payload(response.text).split("^"):
        parts = item.split("~")
        if len(parts) < 5:
            continue
        market, code, name, pinyin, typ = (p.strip() for p in parts[:5])
        if market not in ("sh", "sz", "bj") or not re.fullmatch(r"\d{6}", code):
            continue
        if not _supported_instrument_type(code, typ):
            continue
        hits.append({
            "code": code, "name": name,
            "pinyin": pinyin.lower(), "type": typ,
        })
    return hits


def search_instruments(q: str, limit: int = 10) -> list:
    """股票 + 场内基金统一搜索：腾讯 smartbox 优先，A 股名录兜底。

    腾讯返回结果包含 ETF/LOF，因此「513310」「中韩半导体」「zhbdt」都能命中；
    网络失败时仍返回本地 A 股搜索结果，不影响原有能力。空结果不写缓存，
    避免一次上游抖动把 ETF 名称搜索钉死五分钟。
    """
    q = (q or "").strip()
    if not q:
        return []
    key = (q.lower(), limit)
    now = time.time()
    hit = _INSTRUMENT_SEARCH_CACHE.get(key)
    if hit and now - hit[0] < _INSTRUMENT_SEARCH_TTL:
        return hit[1]

    merged: list[dict] = []
    seen: set[str] = set()
    for item in _search_tencent_instruments(q):
        if item["code"] in seen:
            continue
        seen.add(item["code"])
        merged.append(item)
    for item in search_stocks(q, limit=limit):
        if item["code"] in seen:
            continue
        seen.add(item["code"])
        merged.append({**item, "type": "GP-A"})
    merged = merged[:limit]
    if merged:
        _INSTRUMENT_SEARCH_CACHE[key] = (now, merged)
    return merged


# ─────────────────────────────────────────────────────────────────────────
# Layer 6 基础数据层
# ─────────────────────────────────────────────────────────────────────────
def eastmoney_stock_info(code: str) -> dict:
    code = normalize_code(code)
    url = "https://push2.eastmoney.com/api/qt/stock/get"
    params = {
        "fltt": "2", "invt": "2",
        "fields": "f57,f58,f84,f85,f127,f116,f117,f189,f43",
        "secid": secid(code),
    }
    try:
        r = em_get(url, params=params, headers={"User-Agent": UA}, timeout=10)
        d = r.json().get("data") or {}
    except Exception:
        return {}
    if not d:
        return {}
    return {
        "code": d.get("f57", ""), "name": d.get("f58", ""),
        "industry": d.get("f127", ""),
        "total_shares": d.get("f84", 0), "float_shares": d.get("f85", 0),
        "mcap": d.get("f116", 0), "float_mcap": d.get("f117", 0),
        "list_date": str(d.get("f189", "")), "price": d.get("f43", 0),
    }


def mootdx_finance(code: str) -> dict:
    """mootdx 财务快照（EPS/ROE/净利等）。mootdx 不可达时返回 {}。"""
    client = tdx_client()
    if client is None:
        return {}
    try:
        fin = client.finance(symbol=normalize_code(code))
        if isinstance(fin, pd.DataFrame):
            if fin.empty:
                return {}
            row = fin.iloc[0].to_dict()
        elif isinstance(fin, list):
            row = fin[0] if fin else {}
        elif isinstance(fin, dict):
            row = fin
        else:
            return {}
        # 只挑常用字段
        keys = ["eps", "bvps", "roe", "profit", "income", "zongguben",
                "liutongguben", "meigujingzichan", "meiguweifeipeili"]
        out = {}
        for k in keys:
            if k in row:
                v = row[k]
                try:
                    out[k] = float(v)
                except (ValueError, TypeError):
                    out[k] = v
        return out
    except Exception:
        return {}


def sina_financial_report(code: str, report_type: str = "lrb", num: int = 8) -> list:
    """新浪财报三表。report_type: fzb/lrb/llb。"""
    code = normalize_code(code)
    prefix = get_prefix(code)
    url = ("https://quotes.sina.cn/cn/api/openapi.php/"
           "CompanyFinanceService.getFinanceReport2022")
    params = {"paperCode": f"{prefix}{code}", "source": report_type,
              "type": "0", "page": "1", "num": str(num)}
    try:
        r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=15)
        report_list = (r.json().get("result", {}).get("data", {})
                       .get("report_list", {})) or {}
    except Exception:
        return []
    rows = []
    for period in sorted(report_list.keys(), reverse=True)[:num]:
        obj = report_list[period]
        rec = {"报告期": f"{period[:4]}-{period[4:6]}-{period[6:8]}"}
        for it in obj.get("data", []) or []:
            title = it.get("item_title", "")
            if not title or it.get("item_value") is None:
                continue
            rec[title] = it.get("item_value")
            tongbi = it.get("item_tongbi")
            if tongbi not in (None, ""):
                rec[title + "_同比"] = tongbi
        rows.append(rec)
    return rows


# ─────────────────────────────────────────────────────────────────────────
# Layer 3 信号层（板块/资金流/龙虎榜/解禁/行业）
# ─────────────────────────────────────────────────────────────────────────
def eastmoney_concept_blocks(code: str) -> dict:
    code = normalize_code(code)
    market_code = secid(code).split(".")[0]
    params = {
        "fltt": "2", "invt": "2", "secid": f"{market_code}.{code}",
        "spt": "3", "pi": "0", "pz": "200", "po": "1",
        "fields": "f12,f14,f3,f128",
    }
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"}
    try:
        r = em_get("https://push2.eastmoney.com/api/qt/slist/get",
                   params=params, headers=headers, timeout=15)
        d = r.json()
    except Exception:
        return {"total": 0, "boards": [], "concept_tags": []}
    diff = (d.get("data") or {}).get("diff") or {}
    items = diff.values() if isinstance(diff, dict) else diff
    boards = []
    for it in items:
        boards.append({
            "name": it.get("f14", ""), "code": it.get("f12", ""),
            "change_pct": it.get("f3", ""), "lead_stock": it.get("f128", ""),
        })
    return {"total": len(boards), "boards": boards,
            "concept_tags": [b["name"] for b in boards]}


def eastmoney_fund_flow_minute(code: str) -> list:
    code = normalize_code(code)
    url = "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"
    params = {"secid": secid(code), "klt": 1, "fields1": "f1,f2,f3,f7",
              "fields2": "f51,f52,f53,f54,f55,f56,f57"}
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/",
               "Origin": "https://quote.eastmoney.com"}
    try:
        r = em_get(url, params=params, headers=headers, timeout=10)
        klines = r.json().get("data", {}).get("klines", [])
    except Exception:
        return []
    rows = []
    for line in klines:
        p = line.split(",")
        if len(p) >= 6:
            rows.append({"time": p[0], "main_net": float(p[1]),
                         "small_net": float(p[2]), "mid_net": float(p[3]),
                         "large_net": float(p[4]), "super_net": float(p[5])})
    return rows


def stock_fund_flow_120d(code: str) -> list:
    code = normalize_code(code)
    market_code = secid(code).split(".")[0]
    url = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
    params = {
        "secid": f"{market_code}.{code}", "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
        "lmt": "120",
    }
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/",
               "Origin": "https://quote.eastmoney.com"}
    try:
        r = em_get(url, params=params, headers=headers, timeout=15)
        klines = r.json().get("data", {}).get("klines", [])
    except Exception:
        return []
    rows = []
    for line in klines:
        p = line.split(",")
        if len(p) >= 7:
            def g(i):
                return float(p[i]) if p[i] != "-" else 0.0
            rows.append({"date": p[0], "main_net": g(1), "small_net": g(2),
                         "mid_net": g(3), "large_net": g(4), "super_net": g(5)})
    return rows


def industry_comparison(top_n: int = 20) -> dict:
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    params = {
        "pn": "1", "pz": "100", "po": "1", "np": "1", "fltt": "2", "invt": "2",
        "fs": "m:90+t:2",
        "fields": "f2,f3,f4,f12,f13,f14,f104,f105,f109,f128,f136,f140,f141,f207",
    }
    try:
        r = em_get(url, params=params, headers={"User-Agent": UA}, timeout=15)
        items = r.json().get("data", {}).get("diff", [])
    except Exception:
        return {"top": [], "bottom": [], "total": 0}
    if isinstance(items, dict):
        items = list(items.values())
    if not items:
        return {"top": [], "bottom": [], "total": 0}

    def number(value):
        if value in (None, "", "-"):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    rows = []
    for i, it in enumerate(items):
        rows.append({
            "rank": i + 1, "name": it.get("f14", ""), "change_pct": number(it.get("f3")),
            "code": it.get("f12", ""), "up_count": it.get("f104", 0),
            "down_count": it.get("f105", 0), "leader": it.get("f140", ""),
            "leader_change": number(it.get("f136")), "change_5d_pct": number(it.get("f109")),
        })
    return {"top": rows[:top_n], "bottom": rows[-top_n:], "total": len(rows)}


def eastmoney_board_quotes(codes: list[str]) -> dict:
    """按板块代码批量取当日行情，返回 {板块代码: 行}，行字段与 industry_comparison 的行一致。

    一条请求覆盖全部代码，不受当日涨跌排名的限制。行情快照按代码取板块用这个函数，
    不要在涨跌排名列表里按名称找：排名列表只有前 100 和后 100，名称的子串匹配还会把
    “半导体设备”对到“半导体”上。网络失败、空信封和坏行按数据层约定返回空字典。
    """
    wanted = [c for c in dict.fromkeys(str(c).strip() for c in codes) if re.fullmatch(r"BK\d+", c)]
    if not wanted:
        return {}
    try:
        r = em_get(
            "https://push2.eastmoney.com/api/qt/ulist.np/get",
            params={
                "fltt": "2", "invt": "2",
                "fields": "f3,f12,f14,f104,f105,f109,f136,f140",
                "secids": ",".join(f"90.{code}" for code in wanted),
            },
            headers={"User-Agent": UA}, timeout=15,
        )
        items = r.json().get("data", {}).get("diff", []) or []
    except Exception:
        return {}
    if isinstance(items, dict):
        items = list(items.values())

    def number(value):
        if value in (None, "", "-"):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    result = {}
    for it in items:
        code = it.get("f12", "")
        if not code:
            continue
        result[code] = {
            "name": it.get("f14", ""), "change_pct": number(it.get("f3")),
            "code": code, "up_count": it.get("f104", 0),
            "down_count": it.get("f105", 0), "leader": it.get("f140", ""),
            "leader_change": number(it.get("f136")), "change_5d_pct": number(it.get("f109")),
        }
    return result


def eastmoney_industry_fund_snapshot() -> list[dict]:
    """行业板块当日累计资金流快照，单位为元。

    这是一个上游数据适配函数：只负责把东财 clist 字段映射成稳定的扁平结构，
    不负责入库或补齐时间帧。网络失败、空信封和坏行都按数据层约定返回空列表。
    """
    urls = (
        "https://push2delay.eastmoney.com/api/qt/clist/get",
        "https://push2.eastmoney.com/api/qt/clist/get",
    )
    params = {
        "pn": "1", "pz": "100", "po": "1", "np": "1", "fid": "f62",
        # 与东财板块资金页 list.js 保持一致：行业排行是 s:4，不是旧行情榜的 t:2。
        "fltt": "2", "invt": "2", "fs": "m:90+s:4",
        "fields": "f3,f12,f14,f62,f66,f72,f78,f84,f124,f140",
    }
    items = []
    for url in urls:
        attempts = 2 if "push2delay" in url else 1
        for _ in range(attempts):
            candidate = []
            try:
                # pz=300 会被部分节点直接断开；100 条/页稳定。全页必须全部成功，
                # 否则拒绝写入一个看似完整、实则缺尾部板块的帧。
                for page in range(1, 11):
                    params["pn"] = str(page)
                    response = em_get(
                        url,
                        params=params,
                        headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/bkzj/hy.html"},
                        timeout=15,
                    )
                    data = response.json().get("data") or {}
                    page_items = data.get("diff") or []
                    if isinstance(page_items, dict):
                        page_items = list(page_items.values())
                    if not page_items:
                        raise ValueError("empty industry fund-flow page")
                    candidate.extend(page_items)

                    total = int(data.get("total") or len(page_items))
                    total_pages = max(1, math.ceil(total / int(params["pz"])))
                    if total_pages > 10:
                        raise ValueError("unexpected industry fund-flow page count")
                    if page >= total_pages:
                        items = candidate
                        break
            except Exception:
                continue
            if items:
                break
        if items:
            break
    if not items:
        return []

    def number(value):
        if value in (None, "", "-"):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    rows = []
    for item in items:
        code = str(item.get("f12") or "").strip()
        name = str(item.get("f14") or "").strip()
        main_net = number(item.get("f62"))
        if not code or not name or main_net is None:
            continue
        rows.append({
            "code": code,
            "name": name,
            "change_pct": number(item.get("f3")),
            "main_net": main_net,
            "super_net": number(item.get("f66")),
            "large_net": number(item.get("f72")),
            "mid_net": number(item.get("f78")),
            "small_net": number(item.get("f84")),
            "leader": str(item.get("f140") or "").strip(),
            "source_time": item.get("f124"),
        })
    return rows


def eastmoney_board_fund_top(board_code: str, limit: int = 10) -> list[dict]:
    """单个 BK 行业按当日主力净流入排序的官方成分股 TOP10。"""
    board_code = str(board_code or "").strip().upper()
    if not re.fullmatch(r"BK\d+", board_code):
        return []
    try:
        limit = max(1, min(int(limit), 10))
    except (TypeError, ValueError):
        return []

    urls = (
        "https://push2delay.eastmoney.com/api/qt/clist/get",
        "https://push2.eastmoney.com/api/qt/clist/get",
    )
    params = {
        "pn": "1", "pz": str(limit), "po": "1", "np": "1", "fid": "f62",
        "fltt": "2", "invt": "2", "fs": f"b:{board_code}",
        "fields": "f2,f3,f12,f14,f62,f124",
    }
    items = []
    for url in urls:
        attempts = 2 if "push2delay" in url else 1
        for _ in range(attempts):
            try:
                response = em_get(
                    url,
                    params=params,
                    headers={"User-Agent": UA, "Referer": "https://data.eastmoney.com/bkzj/hy.html"},
                    timeout=15,
                )
                data = response.json().get("data") or {}
                items = data.get("diff") or []
                if isinstance(items, dict):
                    items = list(items.values())
                if not items:
                    raise ValueError("empty board fund-flow response")
            except Exception:
                items = []
                continue
            break
        if items:
            break
    if not items:
        return []

    def number(value):
        if value in (None, "", "-"):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    rows = []
    for item in items:
        code = normalize_code(str(item.get("f12") or ""))
        name = str(item.get("f14") or "").strip()
        main_net = number(item.get("f62"))
        if len(code) != 6 or not name or main_net is None:
            continue
        rows.append({
            "code": code,
            "name": name,
            "main_net": main_net,
            "price": number(item.get("f2")),
            "change_pct": number(item.get("f3")),
            "source_time": item.get("f124"),
        })
    rows.sort(key=lambda row: (-row["main_net"], row["code"]))
    return rows[:limit]


def eastmoney_board_index() -> list[dict]:
    """全市场行业(t:2)+概念(t:3)板块名单，用于按板块名模糊匹配（见 routers/discover.py）。"""
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    boards = []
    for t in ("2", "3"):
        params = {
            "pn": "1", "pz": "300", "po": "1", "np": "1", "fltt": "2", "invt": "2",
            "fs": f"m:90+t:{t}",
            "fields": "f3,f12,f14",
        }
        try:
            r = em_get(url, params=params, headers={"User-Agent": UA}, timeout=15)
            items = r.json().get("data", {}).get("diff", [])
        except Exception:
            continue
        if isinstance(items, dict):
            items = list(items.values())
        for it in items:
            boards.append({
                "code": it.get("f12", ""), "name": it.get("f14", ""),
                "change_pct": it.get("f3", 0),
            })
    return boards


def eastmoney_board_constituents(board_code: str) -> list[dict]:
    """给定板块 BK 代码，拉成分股列表（代码+名称，不含行情，行情另走 tencent_quote）。"""
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    params = {
        "pn": "1", "pz": "500", "po": "1", "np": "1", "fltt": "2", "invt": "2",
        "fs": f"b:{board_code}",
        "fields": "f12,f14",
    }
    try:
        r = em_get(url, params=params, headers={"User-Agent": UA}, timeout=15)
        items = r.json().get("data", {}).get("diff", [])
    except Exception:
        return []
    if isinstance(items, dict):
        items = list(items.values())
    return [{"code": it.get("f12", ""), "name": it.get("f14", "")} for it in items]


# ── 涨停 / 炸板 / 跌停股池（东财 push2ex，连板天梯的数据底座）──────────────
# 三个池子同 host、同 dpt、同响应信封，只有 path 和默认排序不同，所以合成一个
# 参数化入口（跟 eastmoney_datacenter / eastmoney_board_constituents 的写法一致）。
# 注意 dpt 三个池子都必须是 wz.ztzt：传 wz.zbgc / wz.dtgc 会拿到空信封。
_POOL_ENDPOINTS: dict[str, tuple[str, str]] = {
    "zt": ("getTopicZTPool", "fbt:asc"),   # 涨停
    "zb": ("getTopicZBPool", "fbt:asc"),   # 炸板
    "dt": ("getTopicDTPool", "fund:asc"),  # 跌停
}


def eastmoney_pool(kind: str, trade_date: str, page_size: int = 300) -> list[dict]:
    """东财股池原始行。kind ∈ {zt, zb, dt}，trade_date 为 YYYYMMDD。

    字段不做重命名（p 是 ×1000 的整数、fbt/lbt 是 HHMMSS 整数），交给调用方按
    展示需要转换——保持本层「一个数据源 → 一个扁平结构」的职责。
    非交易日 / 当日尚无封板 → data.tc=0、pool=[]；被限流 → data 为 None。
    两种情况都返回 []。
    """
    endpoint = _POOL_ENDPOINTS.get(kind)
    if not endpoint or not trade_date:
        return []
    path, sort_by = endpoint
    params = {
        "ut": "7eea3edcaed734bea9cbfc24409ed989", "dpt": "wz.ztzt",
        "Pageindex": "0", "pagesize": str(page_size), "sort": sort_by,
        "date": trade_date, "_": str(int(time.time() * 1000)),
    }
    try:
        r = em_get(f"https://push2ex.eastmoney.com/{path}", params=params,
                   headers={"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"},
                   timeout=15)
        data = r.json().get("data")
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    return data.get("pool") or []


def resolve_pool_trade_date(max_back: int = 14) -> tuple[str, list[dict]]:
    """从今天往前找最近一个涨停池有数据的交易日，返回 (YYYYMMDD, 涨停池原始行)。

    股池接口强制要求 date 参数，且盘前 / 周末 / 节假日会返回空池——不回退的话
    页面在 09:25 前会一直是空的。周末在本地直接跳过，不浪费 em_get 的 2.5s 配额；
    节假日只能靠空结果试探。全部落空返回 ("", [])，由路由层降级成空看板。

    max_back 是「日历天」而不是「交易日」，所以必须放得够宽以跨过 A 股最长的连续
    休市：国庆/春节前后能连休 8~9 天。取 7 会在长假里翻车——例如 2026 国庆休
    10-01~10-08，用户在 10-08 打开页面时，往前 7 天只到 10-02，够不到最后一个
    交易日 09-30，页面就会空着。14 天能覆盖到目前为止最长的休市加上两侧周末。
    代价只在「全都为空」的极端情况（上游挂了）才付：那时会连打约 10 次探测，
    但这种情况路由层会回落到上一次的好数据，UI 不至于空白。
    """
    day = datetime.now()
    for _ in range(max_back):
        if day.weekday() < 5:  # 0-4 = 周一~周五
            trade_date = day.strftime("%Y%m%d")
            rows = eastmoney_pool("zt", trade_date)
            if rows:
                return trade_date, rows
        day -= timedelta(days=1)
    return "", []


def dragon_tiger_board(code: str, trade_date: str, look_back: int = 30) -> dict:
    code = normalize_code(code)
    start = datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=look_back)
    start_str = start.strftime("%Y-%m-%d")
    records = []
    data = eastmoney_datacenter(
        "RPT_DAILYBILLBOARD_DETAILSNEW",
        filter_str=(f"(TRADE_DATE>='{start_str}')(TRADE_DATE<='{trade_date}')"
                    f"(SECURITY_CODE=\"{code}\")"),
        page_size=50, sort_columns="TRADE_DATE", sort_types="-1",
    )
    for row in data:
        records.append({
            "date": str(row.get("TRADE_DATE", ""))[:10],
            "reason": row.get("EXPLANATION", ""),
            "net_buy": round((row.get("BILLBOARD_NET_AMT") or 0) / 10000, 1),
            "turnover": round(float(row.get("TURNOVERRATE") or 0), 2),
        })
    seats = {"buy": [], "sell": []}
    buy_data, sell_data = [], []
    if records:
        latest = records[0]["date"]
        buy_data = eastmoney_datacenter(
            "RPT_BILLBOARD_DAILYDETAILSBUY",
            filter_str=f"(TRADE_DATE='{latest}')(SECURITY_CODE=\"{code}\")",
            page_size=10, sort_columns="BUY", sort_types="-1")
        for row in buy_data[:5]:
            seats["buy"].append({
                "name": row.get("OPERATEDEPT_NAME", ""),
                "buy_amt": round((row.get("BUY") or 0) / 10000, 1),
                "sell_amt": round((row.get("SELL") or 0) / 10000, 1),
                "net": round((row.get("NET") or 0) / 10000, 1)})
        sell_data = eastmoney_datacenter(
            "RPT_BILLBOARD_DAILYDETAILSSELL",
            filter_str=f"(TRADE_DATE='{latest}')(SECURITY_CODE=\"{code}\")",
            page_size=10, sort_columns="SELL", sort_types="-1")
        for row in sell_data[:5]:
            seats["sell"].append({
                "name": row.get("OPERATEDEPT_NAME", ""),
                "buy_amt": round((row.get("BUY") or 0) / 10000, 1),
                "sell_amt": round((row.get("SELL") or 0) / 10000, 1),
                "net": round((row.get("NET") or 0) / 10000, 1)})
    return {"records": records, "seats": seats}


def margin_trading(code: str, page_size: int = 30) -> list:
    code = normalize_code(code)
    data = eastmoney_datacenter(
        "RPTA_WEB_RZRQ_GGMX", filter_str=f'(SCODE="{code}")',
        page_size=page_size, sort_columns="DATE", sort_types="-1")
    rows = []
    for row in data:
        rows.append({
            "date": str(row.get("DATE", ""))[:10], "rzye": row.get("RZYE", 0),
            "rzmre": row.get("RZMRE", 0), "rzche": row.get("RZCHE", 0),
            "rqye": row.get("RQYE", 0), "rqmcl": row.get("RQMCL", 0),
            "rzrqye": row.get("RZRQYE", 0)})
    return rows


def block_trade(code: str, page_size: int = 20) -> list:
    code = normalize_code(code)
    data = eastmoney_datacenter(
        "RPT_DATA_BLOCKTRADE", filter_str=f'(SECURITY_CODE="{code}")',
        page_size=page_size, sort_columns="TRADE_DATE", sort_types="-1")
    rows = []
    for row in data:
        close = row.get("CLOSE_PRICE") or 0
        deal = row.get("DEAL_PRICE") or 0
        premium = ((deal / close - 1) * 100) if close else 0
        rows.append({
            "date": str(row.get("TRADE_DATE", ""))[:10], "price": deal,
            "close": close, "premium_pct": round(premium, 2),
            "vol": row.get("DEAL_VOLUME", 0), "amount": row.get("DEAL_AMT", 0),
            "buyer": row.get("BUYER_NAME", ""), "seller": row.get("SELLER_NAME", "")})
    return rows


def holder_num_change(code: str, page_size: int = 10) -> list:
    code = normalize_code(code)
    data = eastmoney_datacenter(
        "RPT_HOLDERNUMLATEST", filter_str=f'(SECURITY_CODE="{code}")',
        page_size=page_size, sort_columns="END_DATE", sort_types="-1")
    rows = []
    for row in data:
        rows.append({
            "date": str(row.get("END_DATE", ""))[:10],
            "holder_num": row.get("HOLDER_NUM", 0),
            "change_num": row.get("HOLDER_NUM_CHANGE", 0),
            "change_ratio": row.get("HOLDER_NUM_RATIO", 0),
            "avg_shares": row.get("AVG_FREE_SHARES", 0)})
    return rows


def dividend_history(code: str, page_size: int = 20) -> list:
    code = normalize_code(code)
    data = eastmoney_datacenter(
        "RPT_SHAREBONUS_DET", filter_str=f'(SECURITY_CODE="{code}")',
        page_size=page_size, sort_columns="EX_DIVIDEND_DATE", sort_types="-1")
    rows = []
    for row in data:
        rows.append({
            "date": str(row.get("EX_DIVIDEND_DATE", ""))[:10],
            "bonus_rmb": row.get("PRETAX_BONUS_RMB", 0),
            "transfer_ratio": row.get("TRANSFER_RATIO", 0),
            "bonus_ratio": row.get("BONUS_RATIO", 0),
            "plan": row.get("ASSIGN_PROGRESS", "")})
    return rows


def lockup_expiry(code: str, trade_date: str, forward_days: int = 90) -> dict:
    code = normalize_code(code)
    history_data = eastmoney_datacenter(
        "RPT_LIFT_STAGE", filter_str=f"(SECURITY_CODE=\"{code}\")",
        page_size=15, sort_columns="FREE_DATE", sort_types="-1")
    history = [{
        "date": str(r.get("FREE_DATE", ""))[:10],
        "type": r.get("LIMITED_STOCK_TYPE", ""),
        "shares": r.get("FREE_SHARES_NUM", 0),
        "ratio": r.get("FREE_RATIO", 0)} for r in history_data]
    end = (datetime.strptime(trade_date, "%Y-%m-%d")
           + timedelta(days=forward_days)).strftime("%Y-%m-%d")
    up_data = eastmoney_datacenter(
        "RPT_LIFT_STAGE",
        filter_str=(f"(SECURITY_CODE=\"{code}\")(FREE_DATE>='{trade_date}')"
                    f"(FREE_DATE<='{end}')"),
        page_size=20, sort_columns="FREE_DATE", sort_types="1")
    upcoming = [{
        "date": str(r.get("FREE_DATE", ""))[:10],
        "type": r.get("LIMITED_STOCK_TYPE", ""),
        "shares": r.get("FREE_SHARES_NUM", 0),
        "ratio": r.get("FREE_RATIO", 0)} for r in up_data]
    return {"history": history, "upcoming": upcoming}


# ─────────────────────────────────────────────────────────────────────────
# Layer 2 研报层 + 估值
# ─────────────────────────────────────────────────────────────────────────
REPORT_API = "https://reportapi.eastmoney.com/report/list"


def eastmoney_reports(code: str, max_pages: int = 2) -> list:
    code = normalize_code(code)
    all_records = []
    for page in range(1, max_pages + 1):
        params = {
            "industryCode": "*", "pageSize": "100", "industry": "*",
            "rating": "*", "ratingChange": "*",
            "beginTime": "2000-01-01", "endTime": "2030-01-01",
            "pageNo": str(page), "fields": "", "qType": "0",
            "orgCode": "", "code": code, "rcode": "",
            "p": str(page), "pageNum": str(page), "pageNumber": str(page),
        }
        try:
            r = em_get(REPORT_API, params=params,
                       headers={"Referer": "https://data.eastmoney.com/"}, timeout=30)
            d = r.json()
        except Exception:
            break
        rows = d.get("data") or []
        if not rows:
            break
        for r0 in rows:
            all_records.append({
                "title": r0.get("title", ""),
                "date": (r0.get("publishDate") or "")[:10],
                "org": r0.get("orgSName", ""),
                "rating": r0.get("emRatingName", ""),
                "industry": r0.get("indvInduName", ""),
                "eps_this": r0.get("predictThisYearEps"),
                "eps_next": r0.get("predictNextYearEps"),
                "info_code": r0.get("infoCode", ""),
                "pdf_url": (f"https://pdf.dfcfw.com/pdf/H3_{r0.get('infoCode','')}_1.pdf"
                            if r0.get("infoCode") else ""),
            })
        if page >= (d.get("TotalPage", 1) or 1):
            break
    return all_records


def eastmoney_industry_reports(industry_code: str = "*", limit: int = 10,
                               begin: str = "2024-01-01") -> list:
    """行业研报元数据。只返回列表信息，不下载或转存付费 PDF 正文。"""
    params = {
        "industryCode": industry_code or "*", "pageSize": str(max(limit, 1)),
        "industry": "*", "rating": "*", "ratingChange": "*",
        "beginTime": begin, "endTime": "2030-01-01", "pageNo": "1",
        "fields": "", "qType": "1",
    }
    try:
        response = em_get(
            REPORT_API, params=params,
            headers={"Referer": "https://data.eastmoney.com/"}, timeout=30,
        )
        rows = response.json().get("data") or []
    except Exception:
        return []
    return [{
        "title": row.get("title", ""),
        "date": (row.get("publishDate") or "")[:10],
        "org": row.get("orgSName", ""),
        "industry": row.get("industryName", ""),
        "rating": row.get("emRatingName", ""),
        "info_code": row.get("infoCode", ""),
    } for row in rows[:limit]]


def ths_eps_forecast(code: str) -> list:
    """同花顺机构一致预期 EPS。返回表格行列表（dict）。无覆盖返回 []。"""
    code = normalize_code(code)
    url = f"https://basic.10jqka.com.cn/new/{code}/worth.html"
    headers = {"User-Agent": UA, "Referer": "https://basic.10jqka.com.cn/"}
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.encoding = "gbk"
        dfs = pd.read_html(StringIO(r.text))
    except Exception:
        return []
    target = None
    for df in dfs:
        cols = [str(c) for c in df.columns]
        if any("每股收益" in c or "均值" in c for c in cols):
            target = df
            break
    if target is None:
        target = dfs[0] if dfs else None
    if target is None or target.empty:
        return []
    target = target.fillna("")
    return target.to_dict(orient="records")


def _ths_pick(records: list, name: str):
    """从 ths_eps_forecast 行里按列名模糊取值。"""
    if not records:
        return None
    row = records[0]
    for k, v in row.items():
        if name in str(k):
            return v
    return None


def full_valuation(code: str) -> dict:
    """单票估值：前向PE / PEG / PE消化年数。"""
    code = normalize_code(code)
    q = tencent_quote([code]).get(code, {})
    price = q.get("price", 0)
    records = ths_eps_forecast(code)
    eps_cur = eps_next = None
    analyst_count = 0
    try:
        v = _ths_pick(records, "均值")
        eps_cur = float(v) if v not in (None, "") else None
    except (ValueError, TypeError):
        eps_cur = None
    cnt = _ths_pick(records, "预测机构数")
    try:
        analyst_count = int(float(cnt)) if cnt not in (None, "") else 0
    except (ValueError, TypeError):
        analyst_count = 0
    if len(records) >= 2:
        row2 = records[1]
        for k, val in row2.items():
            if "均值" in str(k):
                try:
                    eps_next = float(val) if val not in (None, "") else None
                except (ValueError, TypeError):
                    eps_next = None
                break

    pe_fwd = price / eps_cur if eps_cur else None
    cagr = (eps_next / eps_cur - 1) if (eps_cur and eps_next) else 0
    peg = pe_fwd / (cagr * 100) if (pe_fwd and cagr > 0) else None
    digest = (math.log(pe_fwd / 30) / math.log(1 + cagr)
              if (pe_fwd and pe_fwd > 30 and cagr > 0) else 0)
    return {
        "name": q.get("name", ""), "price": price, "mcap_yi": q.get("mcap_yi", 0),
        "pe_ttm": q.get("pe_ttm", 0), "pb": q.get("pb", 0),
        "eps_cur": eps_cur, "eps_next": eps_next,
        "pe_fwd": round(pe_fwd, 1) if pe_fwd else None,
        "cagr_pct": round(cagr * 100, 0) if cagr else None,
        "peg": round(peg, 2) if peg else None,
        "digest_years": round(digest, 1), "analyst_count": analyst_count,
        "eps_table": records,
    }


# ─────────────────────────────────────────────────────────────────────────
# Layer 5 新闻层 + Layer 10 舆情互动
# ─────────────────────────────────────────────────────────────────────────
def eastmoney_stock_news(code: str, page_size: int = 20) -> list:
    code = normalize_code(code)
    url = "https://search-api-web.eastmoney.com/search/jsonp"
    inner = json.dumps({
        "uid": "", "keyword": code, "type": ["cmsArticleWebOld"],
        "client": "web", "clientType": "web", "clientVersion": "curr",
        "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "default",
                  "pageIndex": 1, "pageSize": page_size, "preTag": "", "postTag": ""}},
    }, separators=(",", ":"))
    params = {"cb": "jQuery_news", "param": inner}
    headers = {"User-Agent": UA, "Referer": "https://so.eastmoney.com/"}
    try:
        r = em_get(url, params=params, headers=headers, timeout=15)
        text = r.text
        d = json.loads(text[text.index("(") + 1: text.rindex(")")])
    except Exception:
        return []
    rows = []
    for a in d.get("result", {}).get("cmsArticleWebOld", []) or []:
        rows.append({
            "title": re.sub(r"<[^>]+>", "", a.get("title", "")),
            "content": re.sub(r"<[^>]+>", "", a.get("content", ""))[:200],
            "time": a.get("date", ""), "source": a.get("mediaName", ""),
            "url": a.get("url", "")})
    return rows


def eastmoney_global_news(
    fast_column: str = "102",
    page_size: int = 50,
    sort_end: str = "",
) -> dict:
    """东方财富 7x24 全球财经快讯（经 em_get 限流）。"""
    url = "https://np-weblist.eastmoney.com/comm/web/getFastNewsList"
    params = {
        "client": "web",
        "biz": "web_724",
        "fastColumn": fast_column,
        "sortEnd": sort_end,
        "pageSize": str(page_size),
        "req_trace": str(uuid.uuid4()),
    }
    headers = {"User-Agent": UA, "Referer": "https://kuaixun.eastmoney.com/"}
    try:
        r = em_get(url, params=params, headers=headers, timeout=10)
        d = r.json()
    except Exception:
        return {"items": [], "sort_end": ""}
    data = d.get("data") or {}
    raw_list = data.get("fastNewsList") or []
    rows = []
    for it in raw_list:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code") or "")
        rows.append({
            "code": code,
            "title": (it.get("title") or "").strip(),
            "summary": (it.get("summary") or "").strip(),
            "show_time": (it.get("showTime") or "").strip(),
            "title_color": it.get("titleColor") or 0,
            "real_sort": str(it.get("realSort") or ""),
            "stock_list": it.get("stockList") if isinstance(it.get("stockList"), list) else [],
            "url": f"https://finance.eastmoney.com/a/{code}.html" if code else "",
        })
    return {"items": rows, "sort_end": str(data.get("sortEnd") or "")}


def cninfo_irm(code: str, page_size: int = 20, page_num: int = 1) -> list:
    """互动易问答（投资者提问 + 公司回复）。"""
    code = normalize_code(code)
    try:
        r1 = requests.post("https://irm.cninfo.com.cn/newircs/index/queryKeyboardInfo",
                           data={"keyWord": code}, headers={"User-Agent": UA}, timeout=10)
        d1 = r1.json().get("data") or []
        if not d1:
            return []
        org_id = d1[0].get("secid")
        params = {"_t": 1, "stockcode": code, "orgId": org_id, "pageSize": page_size,
                  "pageNum": page_num, "keyWord": "", "startDay": "", "endDay": ""}
        r2 = requests.post("https://irm.cninfo.com.cn/newircs/company/question",
                           params=params, headers={"User-Agent": UA}, timeout=10)
        rows = r2.json().get("rows") or []
    except Exception:
        return []
    out = []
    for it in rows:
        pd_ts = it.get("pubDate")
        out.append({
            "company": it.get("companyShortName"),
            "question": it.get("mainContent"),
            "answer": it.get("attachedContent"),
            "answerer": it.get("attachedAuthor"),
            "ask_time": (datetime.fromtimestamp(pd_ts / 1000).strftime("%Y-%m-%d %H:%M")
                         if pd_ts else "")})
    return out


EM_HOT_BODY = {"appId": "appId01", "globalId": "786e4c21-70dc-435a-93bb-38"}


def em_hot_concept(code: str) -> list:
    """个股被市场归到哪些热门概念在炒。"""
    code = normalize_code(code)
    try:
        prefix = get_prefix(code).upper()
        r = requests.post("https://emappdata.eastmoney.com/stockrank/getHotStockRankList",
                          json={**EM_HOT_BODY, "srcSecurityCode": prefix + code},
                          headers={"User-Agent": UA}, timeout=10)
        data = r.json().get("data") or []
    except Exception:
        return []
    return [{"concept": x.get("conceptName"), "bk": x.get("conceptId"),
             "hit": x.get("hitCount")} for x in data]


# ─────────────────────────────────────────────────────────────────────────
# Layer 7 公告层
# ─────────────────────────────────────────────────────────────────────────
_CNINFO_ORGID_MAP: dict = {}


def _cninfo_ts_to_date(ts):
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d")
    return str(ts)[:10] if ts else ""


def _cninfo_orgid(code: str) -> str:
    global _CNINFO_ORGID_MAP
    if not _CNINFO_ORGID_MAP:
        try:
            r = requests.get("http://www.cninfo.com.cn/new/data/szse_stock.json",
                             headers={"User-Agent": UA}, timeout=15)
            _CNINFO_ORGID_MAP = {s["code"]: s["orgId"]
                                 for s in r.json().get("stockList", [])}
        except Exception:
            pass
    org = _CNINFO_ORGID_MAP.get(code)
    if org:
        return org
    prefix = get_prefix(code)
    if prefix == "sh":
        return f"gssh0{code}"
    elif prefix == "bj":
        return f"gsbj0{code}"
    return f"gssz0{code}"


def cninfo_announcements(code: str, page_size: int = 30) -> list:
    code = normalize_code(code)
    url = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
    org_id = _cninfo_orgid(code)
    payload = {
        "stock": f"{code},{org_id}", "tabName": "fulltext",
        "pageSize": str(page_size), "pageNum": "1", "column": "", "category": "",
        "plate": "", "seDate": "", "searchkey": "", "secid": "",
        "sortName": "", "sortType": "", "isHLtitle": "true"}
    headers = {"User-Agent": UA,
               "Content-Type": "application/x-www-form-urlencoded",
               "Referer": "https://www.cninfo.com.cn/new/disclosure",
               "Origin": "https://www.cninfo.com.cn"}
    try:
        r = requests.post(url, data=payload, headers=headers, timeout=15)
        anns = r.json().get("announcements") or []
    except Exception:
        return []
    rows = []
    for it in anns:
        rows.append({
            "title": it.get("announcementTitle", ""),
            "type": it.get("announcementTypeName", ""),
            "date": _cninfo_ts_to_date(it.get("announcementTime")),
            "url": ("https://www.cninfo.com.cn/new/disclosure/detail?annoId="
                    + str(it.get("announcementId", "")))})
    return rows
