"""services/fund.py 单测 — 解析函数喂真实 fixture，上游封装验证缓存守卫。

fixture 均截自 2026-08-20 实测响应（.trellis/tasks/08-20-fund-board/research/api-research.md）。
"""
from __future__ import annotations

import pytest

import cache
from services import astock
from services import fund as fund_service


@pytest.fixture(autouse=True)
def _reset_caches():
    """fund 模块的缓存（ttl_cache 全局存储 + 手写 _CACHE + last-good）全部清空。"""
    cache.clear_cache()
    fund_service._CACHE.clear()
    fund_service._LAST_GOOD_VALUATIONS.clear()
    yield
    cache.clear_cache()
    fund_service._CACHE.clear()
    fund_service._LAST_GOOD_VALUATIONS.clear()


class _Resp:
    """同时模拟 requests.Response 的 .json() 与 .text。"""

    def __init__(self, payload=None, text: str = ""):
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


# ── fixture（实测样本）────────────────────────────────────────────────

VALUATION_SAMPLE = {
    "data": [
        {"NAV": 0.5536, "GZTIME": "2026-08-20 10:34",
         "SHORTNAME": "招商中证白酒指数(LOF)A", "FCODE": "161725",
         "PDATE": "2026-08-19", "GSZZL": 0.25, "GSZ": 0.555},
        {"NAV": 2.925, "GZTIME": None,
         "SHORTNAME": "易方达消费行业股票", "FCODE": "110022",
         "PDATE": "2026-08-19", "GSZZL": None, "GSZ": None},
        {"NAV": 4.6502, "GZTIME": "2026-08-20 10:34",
         "SHORTNAME": "沪深300ETF华泰柏瑞", "FCODE": "510300",
         "PDATE": "2026-08-19", "GSZZL": 0.19, "GSZ": 4.659},
    ],
    "errorCode": 0, "success": True, "totalCount": 28755,
}

SEARCH_SAMPLE = {
    "ErrCode": 0,
    "Datas": [
        {"CODE": "161725", "NAME": "招商中证白酒指数(LOF)A", "JP": "ZSZZBJZSLOFA",
         "CATEGORY": 700, "CATEGORYDESC": "基金",
         "FundBaseInfo": {"FTYPE": "指数型-股票", "JJGS": "招商基金", "JJJL": "侯昊",
                          "DWJZ": 0.5536, "FSRQ": "2026-08-19"}},
        {"CODE": "BK000076", "NAME": "白酒", "JP": "BJ", "CATEGORY": 304,
         "CATEGORYDESC": "板块", "FundBaseInfo": None},
    ],
}

# F10 jjcc：var apidata={ content:"<table>…", arryear:[…] }; 结构与实测一致
def _jjcc_sample() -> str:
    row = (
        "<tr><td>{seq}</td>"
        "<td><a href='//quote.eastmoney.com/unify/r/{secid}'>{code}</a></td>"
        "<td class='tol'><a href='//quote.eastmoney.com/unify/r/{secid}'>{name}</a></td>"
        "<td class='tor'><span data-id='dq{code}'></span></td>"
        "<td class='tor'><span data-id='zd{code}'></span></td>"
        "<td class='xglj'><a href='ccbdxq_110022_{code}.html' class='red'>变动详情</a></td>"
        "<td class='tor'>{ratio}%</td><td class='tor'>{shares}</td>"
        "<td class='tor'>{mv}</td></tr>"
    )
    rows = "".join([
        row.format(seq=1, secid="1.600519", code="600519", name="贵州茅台",
                   ratio="9.77", shares="80.00", mv="94,838.96"),
        row.format(seq=2, secid="0.000333", code="000333", name="美的集团",
                   ratio="9.31", shares="1,196.52", mv="90,372.87"),
        # QDII 重仓的美股 ticker（实测 040046 jjcc，代码列为字母字符串）
        row.format(seq=3, secid="105.AAPL", code="AAPL", name="苹果",
                   ratio="8.52", shares="1,844.00", mv="619,711.78"),
    ])
    header = (
        "<table class='w782 comm tzxq'><thead><tr><th class='first'>序号</th>"
        "<th>股票代码</th><th>股票名称</th><th>最新价</th><th>涨跌幅</th>"
        "<th class='xglj'>相关资讯</th><th>占净值<br />比例</th>"
        "<th class='cgs'>持股数<br />（万股）</th>"
        "<th class='last ccs'>持仓市值<br />（万元）</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )
    head = (
        "<div class='boxitem w790'><h4 class='t'><label class='left'>"
        "<a title='易方达消费行业股票' href='http://fund.eastmoney.com/110022.html'>"
        "易方达消费行业股票</a>&nbsp;&nbsp;2026年2季度股票投资明细</label>"
        "<label class='right lab2 xq505'>&nbsp;&nbsp;&nbsp;&nbsp;来源：天天基金"
        "&nbsp;&nbsp;&nbsp;&nbsp;截止至：<font class='px12'>2026-06-30</font></label></h4>"
        "<div class='space0'></div>"
    )
    # 第二个表格是上一季度，解析必须取第一个（最新报告期）
    older = header.replace("2026年2季度", "2026年1季度").replace("600519", "600809")
    return f"var apidata={{ content:\"{head}{header}{older}\",arryear:[2026,2025]}};"


PINGZHONG_SAMPLE = (
    'var fS_name = "易方达消费行业股票";var fS_code = "110022";'
    "var Data_assetAllocation = "
    '{"series":[{"name":"股票占净比","type":null,"data":[92.52,90.85,89.53,87.19],"yAxis":0},'
    '{"name":"债券占净比","type":null,"data":[1.02,1.15,1.34,1.91],"yAxis":0},'
    '{"name":"现金占净比","type":null,"data":[7.11,8.34,7.43,10.81],"yAxis":0},'
    '{"name":"净资产","type":"line","data":[169.492,150.0094,126.864,97.0596],"yAxis":1}],'
    '"categories":["2025-09-30","2025-12-31","2026-03-31","2026-06-30"]};'
    "var Data_netWorthTrend =[];"
)

LSJZ_SAMPLE = {
    "Data": {"LSJZList": [
        {"FSRQ": "2026-08-19", "DWJZ": "2.9250", "LJJZ": "2.9250", "JZZZL": "-0.07"},
        {"FSRQ": "2026-08-18", "DWJZ": "2.9270", "LJJZ": "2.9270", "JZZZL": "0.83"},
        {"FSRQ": "2026-08-17", "DWJZ": "2.9030", "LJJZ": "2.9030", "JZZZL": ""},
    ]},
    "ErrCode": 0, "TotalCount": 3868,
}


# ── 解析函数 ─────────────────────────────────────────────────────────

def test_parse_valuation_preserves_null_gsz():
    out = fund_service._parse_valuation(VALUATION_SAMPLE)
    assert set(out) == {"161725", "110022", "510300"}
    assert out["161725"]["gszzl"] == 0.25
    assert out["161725"]["gsz"] == 0.555
    assert out["161725"]["gztime"] == "2026-08-20 10:34"
    # GSZ=null 的主动型基金：null ≠ 不存在，必须原样保留
    assert out["110022"]["gsz"] is None
    assert out["110022"]["gszzl"] is None
    assert out["110022"]["gztime"] is None
    assert out["110022"]["nav"] == 2.925


def test_parse_valuation_empty_payload():
    assert fund_service._parse_valuation({}) == {}
    assert fund_service._parse_valuation({"data": None}) == {}


def test_parse_search_filters_non_fund_and_maps_fields():
    out = fund_service._parse_search(SEARCH_SAMPLE)
    assert len(out) == 1
    hit = out[0]
    assert hit["code"] == "161725"
    assert hit["name"] == "招商中证白酒指数(LOF)A"
    assert hit["fund_type"] == "指数型-股票"
    assert hit["company"] == "招商基金"
    assert hit["nav"] == 0.5536
    assert hit["nav_date"] == "2026-08-19"
    assert hit["pinyin"] == "zszzbjzslofa"


def test_parse_jjcc_html_extracts_latest_quarter():
    out = fund_service._parse_jjcc_html(_jjcc_sample())
    assert out["report_date"] == "2026-06-30"
    assert out["report_label"] == "2026年2季度"
    stocks = out["stocks"]
    assert len(stocks) == 3
    assert stocks[0]["code"] == "600519"
    assert stocks[0]["name"] == "贵州茅台"
    assert stocks[0]["ratio"] == 9.77
    assert stocks[0]["shares_wan"] == 80.0
    assert stocks[0]["mv_wan"] == 94838.96  # 千分位逗号必须剥掉
    assert stocks[0]["is_a_share"] is True
    assert stocks[0]["quoteable"] is True
    assert stocks[1]["code"] == "000333"  # pandas 会把 000333 读成 int 333，必须补回前导零
    assert stocks[2]["code"] == "AAPL"    # 美股 ticker 原样保留，不再被丢弃
    assert stocks[2]["ratio"] == 8.52
    assert stocks[2]["is_a_share"] is False
    assert stocks[2]["quoteable"] is True
    assert fund_service._cell_code(float("nan")) == ""   # 空单元格不得变成幻影 000000
    assert fund_service._cell_code(None) == ""
    assert fund_service._cell_code(600519) == "600519"
    assert fund_service._cell_code(333) == "000333"
    assert fund_service._cell_code("aapl") == "AAPL"     # 美股代码统一大写
    assert fund_service._cell_code(" BRK.B ") == "BRK.B"
    assert stocks[1]["name"] == "美的集团"
    assert stocks[1]["ratio"] == 9.31
    assert stocks[1]["shares_wan"] == 1196.52


def test_parse_jjcc_html_marks_overseas_holdings_without_quote_link():
    """513310 的 SK海力士/三星电子只有 data-texch 文本，没有 quote 链接。"""
    overseas = (
        "<tr><td>4</td><td><span data-texch=''>000660</span></td>"
        "<td><span>SK海力士</span></td><td><span data-id='dq000660'>--</span></td>"
        "<td><span data-id='zd000660'>--</span></td><td></td>"
        "<td>14.85%</td><td>19.06</td><td>167,859.74</td></tr>"
    )
    sample = _jjcc_sample().replace("</tbody>", overseas + "</tbody>", 1)

    out = fund_service._parse_jjcc_html(sample)

    korean = next(s for s in out["stocks"] if s["code"] == "000660")
    assert korean["name"] == "SK海力士"
    assert korean["market"] == ""
    assert korean["is_a_share"] is False
    assert korean["quoteable"] is False


def test_parse_jjcc_html_does_not_quote_hong_kong_holdings():
    """港股持仓有详情链接，但腾讯 A 股行情不能直接按 5 位代码报价。"""
    hong_kong = (
        "<tr><td>4</td>"
        "<td><a href='//quote.eastmoney.com/unify/r/116.00700'>00700</a></td>"
        "<td class='tol'><a href='//quote.eastmoney.com/unify/r/116.00700'>腾讯控股</a></td>"
        "<td><span data-id='dq00700'>--</span></td>"
        "<td><span data-id='zd00700'>--</span></td><td></td>"
        "<td>8.00%</td><td>12.00</td><td>80,000.00</td></tr>"
    )
    sample = _jjcc_sample().replace("</tbody>", hong_kong + "</tbody>", 1)

    out = fund_service._parse_jjcc_html(sample)

    tencent = next(s for s in out["stocks"] if s["name"] == "腾讯控股")
    assert tencent["market"] == "116"
    assert tencent["is_a_share"] is False
    assert tencent["quoteable"] is False


def test_parse_jjcc_html_garbage_returns_empty():
    assert fund_service._parse_jjcc_html("") == {}
    assert fund_service._parse_jjcc_html("var apidata={ content:\"<p>维护中</p>\"};") == {}


def test_parse_pingzhong_extracts_latest_allocation():
    out = fund_service._parse_pingzhong(PINGZHONG_SAMPLE)
    assert out["report_date"] == "2026-06-30"
    assert out["stock"] == 87.19
    assert out["bond"] == 1.91
    assert out["cash"] == 10.81


def test_parse_lsjz_maps_rows_newest_first():
    rows = fund_service._parse_lsjz(LSJZ_SAMPLE)
    assert rows[0]["date"] == "2026-08-19"
    assert rows[0]["nav"] == 2.925
    assert rows[0]["change_pct"] == -0.07
    assert rows[2]["change_pct"] is None  # 空字符串增长率 → None


# ── 上游封装：缓存守卫 ────────────────────────────────────────────────

def test_fund_valuations_last_good_guard(monkeypatch):
    calls = []
    payloads = [_Resp(VALUATION_SAMPLE), _Resp({"data": []})]
    monkeypatch.setattr(astock, "em_get",
                        lambda *a, **kw: (calls.append(a), payloads[len(calls) - 1])[1])

    first = fund_service.fund_valuations(["161725", "110022"])
    assert first["161725"]["gszzl"] == 0.25

    # 强制缓存过期后再拉，上游返回空：必须回退到上一次的好数据，不能返回 {}
    cache.clear_cache()
    second = fund_service.fund_valuations(["110022", "161725"])  # 顺序不同 = 同一 key
    assert second == first
    assert len(calls) == 2

    # 全新 key（无 last-good）上游为空 → 空结构，不 raise
    cache.clear_cache()
    payloads.append(_Resp({"data": []}))
    assert fund_service.fund_valuations(["005827"]) == {}


def test_fund_valuations_cached_within_ttl(monkeypatch):
    calls = []
    monkeypatch.setattr(astock, "em_get",
                        lambda *a, **kw: (calls.append(1), _Resp(VALUATION_SAMPLE))[1])
    fund_service.fund_valuations(["161725"])
    fund_service.fund_valuations(["161725"])
    assert len(calls) == 1  # TTL 30s 内第二次命中缓存


def test_fund_valuations_never_raises(monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("network down")
    monkeypatch.setattr(astock, "em_get", boom)
    assert fund_service.fund_valuations(["161725"]) == {}


def test_fund_stock_holdings_empty_not_cached(monkeypatch):
    calls = []
    responses = [_Resp(text="var apidata={ content:\"\"};"), _Resp(text=_jjcc_sample())]
    monkeypatch.setattr(astock, "em_get",
                        lambda *a, **kw: (calls.append(1), responses[len(calls) - 1])[1])

    # 第一次空结果：返回 {} 且不写缓存
    assert fund_service.fund_stock_holdings("110022") == {}
    assert fund_service.cached_stock_holdings("110022") == {}

    # 第二次成功：解析入库
    good = fund_service.fund_stock_holdings("110022")
    assert good["stocks"][0]["code"] == "600519"

    # 之后只读缓存不再打上游
    peek = fund_service.cached_stock_holdings("110022")
    assert peek["report_date"] == "2026-06-30"
    assert len(calls) == 2


def test_fund_nav_history_parses_and_caches(monkeypatch):
    calls = []

    def fake(url, params=None, headers=None, timeout=15, **kw):
        calls.append(params)
        return _Resp(LSJZ_SAMPLE)

    monkeypatch.setattr(astock, "em_get", fake)
    rows = fund_service.fund_nav_history("110022", days=30)
    assert len(rows) == 3
    assert calls[0]["pageSize"] == "30"
    fund_service.fund_nav_history("110022", days=30)
    assert len(calls) == 1  # TTL 12h 内命中缓存


def test_search_funds_via_em_get(monkeypatch):
    seen = {}

    def fake_em_get(url, params=None, headers=None, timeout=15, **kw):
        seen.update({"url": url, "params": params, "headers": headers})
        return _Resp(SEARCH_SAMPLE)

    monkeypatch.setattr(astock, "em_get", fake_em_get)
    out = fund_service.search_funds("白酒")
    assert len(out) == 1 and out[0]["code"] == "161725"
    assert "fundsuggest.eastmoney.com" in seen["url"]
    assert seen["params"]["key"] == "白酒"
    assert fund_service.search_funds("") == []


# ── 自选存储 CRUD（user_id 隔离）──────────────────────────────────────

def test_fund_holdings_crud_and_isolation():
    fund_service.init_db()
    fid = fund_service.add_fund_holding(1, "161725", "招商中证白酒指数(LOF)A", 10000)

    assert fund_service.get_fund_holding(1, "161725")["amount"] == 10000
    assert fund_service.get_fund_holding(2, "161725") is None  # 用户隔离

    rows = fund_service.list_fund_holdings(1)
    assert len(rows) == 1 and rows[0]["code"] == "161725"
    assert fund_service.list_fund_holdings(2) == []

    fund_service.update_fund_amount(1, fid, 20000)
    assert fund_service.get_fund_holding(1, "161725")["amount"] == 20000

    # 其他用户改不动 / 删不掉自己的行
    fund_service.update_fund_amount(2, fid, 1)
    fund_service.remove_fund_holding(2, fid)
    assert fund_service.get_fund_holding(1, "161725")["amount"] == 20000

    fund_service.remove_fund_holding(1, fid)
    assert fund_service.list_fund_holdings(1) == []
