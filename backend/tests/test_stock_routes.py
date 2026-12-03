import pytest
from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def _clear_stock_caches():
    from cache import clear_cache
    from routers import stock as sr

    clear_cache()
    with sr._profile_cache_lock:
        sr._profile_cache.clear()
    yield
    clear_cache()
    with sr._profile_cache_lock:
        sr._profile_cache.clear()


def test_granular_overview_routes_normalize_codes(monkeypatch):
    from routers import stock as sr

    quote = {"name": "贵州茅台", "price": 1700.0}
    kline = {"keys": ["date", "close"], "rows": [{"date": "20260814", "close": "1700"}]}
    info = {"industry": "白酒", "list_date": "20010827"}
    seen = {"quote": [], "kline": [], "profile": []}

    def fake_quote(codes):
        seen["quote"].append(codes)
        return {"600519": quote}

    def fake_kline(code):
        seen["kline"].append(code)
        return kline

    def fake_profile(code):
        seen["profile"].append(code)
        return info

    monkeypatch.setattr(sr.astock, "tencent_quote", fake_quote)
    monkeypatch.setattr(sr.astock, "stock_kline_with_ma", fake_kline)
    monkeypatch.setattr(sr.astock, "eastmoney_stock_info", fake_profile)

    with _client() as client:
        quote_resp = client.get("/api/stock/SH600519/quote")
        kline_resp = client.get("/api/stock/600519.SH/kline")
        profile_resp = client.get("/api/stock/sh600519/profile")

    assert quote_resp.json() == {"code": "600519", "quote": quote}
    assert kline_resp.json() == {"code": "600519", "kline": kline}
    assert profile_resp.json() == {"code": "600519", "info": info}
    assert seen == {
        "quote": [["600519"]],
        "kline": ["600519"],
        "profile": ["600519"],
    }


def test_fast_routes_do_not_call_slow_profile(monkeypatch):
    from routers import stock as sr

    monkeypatch.setattr(
        sr.astock,
        "tencent_quote",
        lambda codes: {codes[0]: {"name": "测试股票"}},
    )
    monkeypatch.setattr(
        sr.astock,
        "stock_kline_with_ma",
        lambda code: {"keys": [], "rows": []},
    )
    monkeypatch.setattr(
        sr.astock,
        "eastmoney_stock_info",
        lambda code: (_ for _ in ()).throw(AssertionError("profile must stay isolated")),
    )

    with _client() as client:
        assert client.get("/api/stock/000001/quote").status_code == 200
        assert client.get("/api/stock/000001/kline").status_code == 200


def test_stock_names_route_returns_directory(monkeypatch):
    from routers import stock as sr

    monkeypatch.setattr(
        sr.astock,
        "stock_directory",
        lambda: [
            {"code": "600519", "name": "贵州茅台", "pinyin": "gzmt"},
            {"code": "000001", "name": "平安银行", "pinyin": "payh"},
        ],
    )

    with _client() as client:
        resp = client.get("/api/stock/names")

    assert resp.status_code == 200
    assert resp.json() == {
        "stocks": [
            {"code": "600519", "name": "贵州茅台"},
            {"code": "000001", "name": "平安银行"},
        ]
    }


def test_search_route_includes_etf_results(monkeypatch):
    from routers import stock as sr

    monkeypatch.setattr(
        sr.astock,
        "search_instruments",
        lambda q, limit=10: [
            {"code": "513310", "name": "中韩半导体ETF华泰柏瑞",
             "pinyin": "zhbdtetfhtbr", "type": "QDII-ETF"}
        ],
    )

    with _client() as client:
        resp = client.get("/api/stock/search", params={"q": "中韩半导体"})

    assert resp.status_code == 200
    assert resp.json()["results"][0]["code"] == "513310"
    assert resp.json()["results"][0]["type"] == "QDII-ETF"


def test_fund_info_route_composes_holdings_and_nav(monkeypatch):
    from routers import stock as sr

    monkeypatch.setattr(
        sr.fund_service,
        "fund_valuations",
        lambda codes: {
            "513310": {
                "code": "513310", "name": "中韩半导体ETF华泰柏瑞",
                "gsz": None, "gszzl": None, "gztime": None,
                "nav": 3.3636, "pdate": "2026-11-27",
            }
        },
    )
    monkeypatch.setattr(
        sr.fund_service,
        "fund_stock_holdings",
        lambda code: {
            "report_date": "2026-09-30", "report_label": "2026年3季度",
            "stocks": [
                {"code": "000660", "name": "SK海力士", "ratio": 14.85,
                 "shares_wan": 19.06, "mv_wan": 167859.74,
                 "market": "", "is_a_share": False, "quoteable": False},
                {"code": "688981", "name": "中芯国际", "ratio": 4.84,
                 "shares_wan": 489.03, "mv_wan": 54766.87,
                 "market": "1", "is_a_share": True, "quoteable": True},
            ],
        },
    )
    monkeypatch.setattr(
        sr.astock,
        "mixed_quote",
        lambda codes: {"688981": {"price": 90.0, "change_pct": 2.0}},
    )
    monkeypatch.setattr(
        sr.fund_service, "fund_asset_allocation",
        lambda code: {"report_date": "2026-09-30", "stock": 98.56,
                      "bond": 0.0, "cash": 1.81},
    )
    monkeypatch.setattr(
        sr.fund_service, "fund_nav_history",
        lambda code, days=30: [{"date": "2026-11-27", "nav": 3.3636,
                                "acc_nav": 3.3636, "change_pct": 11.32}],
    )

    with _client() as client:
        resp = client.get("/api/stock/513310/fund-info")

    assert resp.status_code == 200
    data = resp.json()
    assert data["is_fund"] is True
    assert data["valuation"]["pdate"] == "2026-11-27"
    assert len(data["holdings"]["stocks"]) == 2
    korean = data["holdings"]["stocks"][0]
    a_share = data["holdings"]["stocks"][1]
    assert korean["change_pct"] is None
    assert a_share["change_pct"] == 2.0
    assert a_share["contribution"] == 0.0968
    assert data["asset_allocation"]["stock"] == 98.56
    assert data["nav_history"][0]["nav"] == 3.3636


def test_fund_info_route_returns_flag_for_stock():
    with _client() as client:
        resp = client.get("/api/stock/600519/fund-info")

    assert resp.status_code == 200
    assert resp.json() == {"code": "600519", "is_fund": False}


def test_fund_ai_summary_uses_fund_prompt(monkeypatch):
    from routers import stock as sr

    monkeypatch.setattr(
        sr,
        "_quote_payload",
        lambda code: {"quote": {
            "name": "中韩半导体ETF华泰柏瑞", "price": 3.872,
            "change_pct": 9.94, "amount_wan": 4330159.0,
            "turnover_pct": 423.43, "vol_ratio": 1.74,
            "instrument_type": "ETF", "iopv": 3.6119,
            "premium_pct": 7.2, "nav": 3.3636,
        }},
    )
    monkeypatch.setattr(
        sr.fund_service, "fund_valuations",
        lambda codes: {"513310": {
            "name": "中韩半导体ETF华泰柏瑞", "nav": 3.3636,
            "pdate": "2026-11-27", "gsz": None, "gszzl": None,
        }},
    )
    monkeypatch.setattr(
        sr, "_holdings_with_quotes",
        lambda code: {"report_label": "2026年3季度", "stocks": [
            {"name": "SK海力士", "ratio": 14.85}
        ]},
    )
    monkeypatch.setattr(
        sr.astock, "stock_fund_flow_120d",
        lambda code: [{"main_net": 1e8}] * 20,
    )
    monkeypatch.setattr(
        sr, "fund_summary",
        lambda name, code, facts: f"ETF点评：{name}",
    )

    with _client() as client:
        resp = client.post("/api/stock/513310/ai-summary")

    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "ETF点评" in data["summary"]
    assert "IOPV=3.6119" in data["facts"]


def test_granular_routes_reuse_source_aligned_caches(monkeypatch):
    from routers import stock as sr

    calls = {"quote": 0, "kline": 0, "profile": 0}

    def fake_quote(codes):
        calls["quote"] += 1
        return {codes[0]: {"name": "测试股票"}}

    def fake_kline(code):
        calls["kline"] += 1
        return {"keys": [], "rows": []}

    def fake_profile(code):
        calls["profile"] += 1
        return {"industry": "测试行业"}

    monkeypatch.setattr(sr.astock, "tencent_quote", fake_quote)
    monkeypatch.setattr(sr.astock, "stock_kline_with_ma", fake_kline)
    monkeypatch.setattr(sr.astock, "eastmoney_stock_info", fake_profile)

    with _client() as client:
        for endpoint in ("quote", "kline", "profile"):
            first = client.get(f"/api/stock/000001/{endpoint}")
            second = client.get(f"/api/stock/000001/{endpoint}")
            assert first.status_code == 200
            assert second.json() == first.json()

    assert calls == {"quote": 1, "kline": 1, "profile": 1}


def test_empty_profile_is_not_cached(monkeypatch):
    from routers import stock as sr

    responses = iter([{}, {"industry": "银行"}])
    monkeypatch.setattr(sr.astock, "eastmoney_stock_info", lambda code: next(responses))

    with _client() as client:
        first = client.get("/api/stock/000001/profile")
        second = client.get("/api/stock/000001/profile")

    assert first.json() == {"code": "000001", "info": {}}
    assert second.json() == {"code": "000001", "info": {"industry": "银行"}}


def test_legacy_overview_contract_is_preserved(monkeypatch):
    from routers import stock as sr

    quote = {"name": "平安银行", "price": 10.0}
    kline = {"keys": ["close"], "rows": [{"close": "10.0"}]}
    info = {"industry": "银行", "list_date": "19910403"}
    monkeypatch.setattr(sr.astock, "tencent_quote", lambda codes: {codes[0]: quote})
    monkeypatch.setattr(sr.astock, "stock_kline_with_ma", lambda code: kline)
    monkeypatch.setattr(sr.astock, "eastmoney_stock_info", lambda code: info)

    with _client() as client:
        response = client.get("/api/stock/SZ000001/overview")

    assert response.status_code == 200
    assert response.json() == {
        "code": "000001",
        "quote": quote,
        "info": info,
        "kline": kline,
    }


def test_intraday_route_normalizes_and_parses_minutes(monkeypatch):
    """intraday 端点归一化 code，且分钟明细正确算出增量量与分时均价。"""
    from routers import stock as sr

    class _Resp:
        def json(self):
            # 原始行：HHMM price cum_vol(手) cum_amt(元)
            return {"data": {"sh600838": {
                "data": {"date": "20261026", "data": [
                    "0930 12.10 100 121000.0",
                    "0931 12.20 300 366000.0",
                    "0932 12.15 400 485500.0",
                ]},
                "qt": {"sh600838": ["1", "上海九百", "600838", "12.10", "11.00"]},
            }}}

    monkeypatch.setattr(sr.astock.requests, "get", lambda *a, **kw: _Resp())

    with _client() as client:
        resp = client.get("/api/stock/SH600838/intraday")
        second = client.get("/api/stock/600838/intraday")

    assert resp.status_code == 200
    body = resp.json()
    assert body["date"] == "2026-10-26"
    assert body["prev_close"] == 11.0
    pts = body["points"]
    # 0931：累计量 300-100=200 手增量；均价 366000/(300*100)=12.2（量是手、额是元）
    assert pts[1]["vol"] == 200
    assert abs(pts[1]["avg"] - 12.2) < 0.001
    assert pts[2]["time"] == "09:32"
    assert second.json() == body  # normalize 后同 key，命中缓存


def test_intraday_route_bad_upstream_returns_empty(monkeypatch):
    from routers import stock as sr

    class _Resp:
        def json(self):
            return {"data": {}}

    monkeypatch.setattr(sr.astock.requests, "get", lambda *a, **kw: _Resp())
    with _client() as client:
        resp = client.get("/api/stock/000001/intraday")
    assert resp.status_code == 200
    assert resp.json() == {}


def test_capital_sub_routes_normalize_and_isolate_sources(monkeypatch):
    """资金面子端点各自只调自己的源，且 normalize 后透传 code。"""
    from routers import stock as sr

    called = {name: [] for name in (
        "dragon_tiger_board", "margin_trading", "block_trade",
        "holder_num_change", "dividend_history", "lockup_expiry")}

    def spy(name, ret):
        def inner(code, *args, **kw):
            called[name].append(code)
            return ret
        return inner

    monkeypatch.setattr(sr.astock, "dragon_tiger_board", spy("dragon_tiger_board", {"records": []}))
    monkeypatch.setattr(sr.astock, "margin_trading", spy("margin_trading", []))
    monkeypatch.setattr(sr.astock, "block_trade", spy("block_trade", []))
    monkeypatch.setattr(sr.astock, "holder_num_change", spy("holder_num_change", []))
    monkeypatch.setattr(sr.astock, "dividend_history", spy("dividend_history", []))
    monkeypatch.setattr(sr.astock, "lockup_expiry", spy("lockup_expiry", {"history": [], "upcoming": []}))

    endpoints = {
        "dragon-tiger": "dragon_tiger_board",
        "margin": "margin_trading",
        "block-trade": "block_trade",
        "holders": "holder_num_change",
        "dividends": "dividend_history",
        "lockup": "lockup_expiry",
    }

    with _client() as client:
        for endpoint, fn in endpoints.items():
            before = {k: len(v) for k, v in called.items()}
            resp = client.get(f"/api/stock/SH600519/{endpoint}")
            assert resp.status_code == 200
            after = {k: len(v) for k, v in called.items()}
            assert after[fn] == before[fn] + 1, f"{endpoint} 应恰好调用一次且 code 已归一化"
            # 每个子端点只触发自己的源，其他源计数不变
            assert all(after[other] == before[other] for other in after if other != fn), (
                f"{endpoint} 不应触发其他资金面源")

    # 重复请求命中缓存，不再打到数据层
    with _client() as client:
        for endpoint in endpoints:
            assert client.get(f"/api/stock/600519/{endpoint}").status_code == 200
    assert all(len(v) == 1 for v in called.values())


def test_intraday_history_falls_back_to_archive(tmp_path, monkeypatch):
    """东财窗口外回退本地存档：intraday/{date}.json 命中即返回报告日分时。"""
    from routers import stock as sr
    import json as _json

    arch = tmp_path / "intraday"
    arch.mkdir()
    (arch / "2026-09-01.json.gz").write_bytes(
        __import__("gzip").compress(
            _json.dumps({"600838": {"prev_close": 11.0,
                                "points": [{"time": "09:30", "price": 12.1, "vol": 100, "avg": 12.1},
                                           {"time": "09:31", "price": 12.2, "vol": 50, "avg": 12.15}]}}).encode("utf-8")))
    monkeypatch.setattr(sr, "REPORTS_DIR", tmp_path)
    # 东财窗口外（2026-09-01 距今超 5 日，请求会返回空或异常，走存档）
    with _client() as client:
        resp = client.get("/api/stock/600838/intraday?date=2026-09-01")
    body = resp.json()
    assert body["date"] == "2026-09-01"
    assert body["prev_close"] == 11.0
    assert len(body["points"]) == 2

    # 存档也没有的日期返回空（前端降级）
    with _client() as client:
        empty = client.get("/api/stock/600838/intraday?date=2026-01-01")
    assert empty.status_code == 200
    assert empty.json() == {}


def test_intraday_history_prefers_archive_over_eastmoney(tmp_path, monkeypatch):
    """存档命中时不触达东财（顺序验证）。"""
    from routers import stock as sr
    import json as _json, gzip as _gzip

    arch = tmp_path / "intraday"; arch.mkdir()
    (arch / "2026-10-30.json.gz").write_bytes(_gzip.compress(
        _json.dumps({"001219": {"prev_close": 18.13, "points": [
            {"time": "09:30", "price": 19.94, "vol": 1, "avg": 19.94},
            {"time": "09:31", "price": 19.94, "vol": 1, "avg": 19.94}]}}).encode()))
    monkeypatch.setattr(sr, "REPORTS_DIR", tmp_path)

    def _boom(*a, **kw):
        raise AssertionError("存档命中时不应请求东财")
    monkeypatch.setattr(sr.astock, "eastmoney_intraday_history", _boom)

    with _client() as client:
        resp = client.get("/api/stock/001219/intraday?date=2026-10-30")
    assert resp.json()["prev_close"] == 18.13
