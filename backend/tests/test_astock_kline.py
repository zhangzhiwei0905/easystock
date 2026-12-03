from services import astock


class _JsonResponse:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class _TextResponse:
    def __init__(self, text: str):
        self.text = text
        self.encoding = "utf-8"


def test_fund_codes_use_shanghai_market():
    assert astock.get_prefix("513310") == "sh"
    assert astock.get_prefix("510300") == "sh"
    assert astock.get_prefix("159915") == "sz"
    assert astock.secid("513310") == "1.513310"
    assert astock.secid("159915") == "0.159915"
    assert astock.is_fund_code("513310") is True
    assert astock.is_fund_code("510300") is True
    assert astock.is_fund_code("159915") is True
    assert astock.is_fund_code("600519") is False


def test_tencent_kline_maps_qfq_rows_and_calculates_ma(monkeypatch):
    raw_rows = [
        [f"2026-07-{day:02d}", str(day), str(day), str(day + 1), str(day - 1), str(day * 100)]
        for day in range(1, 21)
    ]
    seen = {}

    def fake_get(url, params, headers, timeout):
        seen.update({"url": url, "params": params, "headers": headers, "timeout": timeout})
        return _JsonResponse({"data": {"sh600519": {"qfqday": raw_rows}}})

    monkeypatch.setattr(astock.requests, "get", fake_get)

    data = astock.tencent_kline_with_ma("SH600519", limit=20)

    assert seen["params"] == {"param": "sh600519,day,,,20,qfq"}
    assert len(data["rows"]) == 20
    assert data["rows"][0]["time"] == "2026-07-01"
    assert data["rows"][4]["ma5avgprice"] == "3.0000"
    assert data["rows"][9]["ma10avgprice"] == "5.5000"
    assert data["rows"][19]["ma20avgprice"] == "10.5000"
    assert data["rows"][19]["volume"] == "2000"


def test_etf_kline_accepts_day_key(monkeypatch):
    raw_rows = [
        ["2026-07-01", "1.00", "1.02", "1.03", "0.99", "1000"],
        ["2026-07-02", "1.02", "1.05", "1.06", "1.01", "1200"],
        ["2026-07-03", "1.05", "1.04", "1.07", "1.03", "900"],
        ["2026-07-06", "1.04", "1.08", "1.09", "1.04", "1100"],
        ["2026-07-07", "1.08", "1.10", "1.11", "1.07", "1300"],
    ]
    seen = {}

    def fake_get(url, params, headers, timeout):
        seen.update({"url": url, "params": params})
        return _JsonResponse({"data": {"sh513310": {"day": raw_rows}}})

    monkeypatch.setattr(astock.requests, "get", fake_get)

    data = astock.tencent_kline_with_ma("513310", limit=5)

    assert "sh513310" in seen["params"]["param"]
    assert len(data["rows"]) == 5
    assert data["rows"][-1]["close"] == "1.10"
    assert data["rows"][-1]["ma5avgprice"] == "1.0580"


def test_etf_kline_falls_back_to_proxy_host(monkeypatch):
    raw_rows = [
        ["2026-07-01", "1.00", "1.02", "1.03", "0.99", "1000"],
        ["2026-07-02", "1.02", "1.05", "1.06", "1.01", "1200"],
    ]
    calls = []

    def fake_get(url, params, headers, timeout):
        calls.append(url)
        if "web.ifzq.gtimg.cn" in url:
            raise RuntimeError("waf 501")
        return _JsonResponse({"data": {"sh513310": {"day": raw_rows}}})

    monkeypatch.setattr(astock.requests, "get", fake_get)

    data = astock.tencent_kline_with_ma("513310", limit=2)

    assert calls == [
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
    ]
    assert len(data["rows"]) == 2


def test_search_instruments_merges_tencent_etf_and_local_stock(monkeypatch):
    monkeypatch.setattr(
        astock.requests,
        "get",
        lambda *args, **kwargs: _TextResponse(
            'v_hint="sh~513310~\\u4e2d\\u97e9\\u534a\\u5bfc\\u4f53ETF~zhbdt~QDII-ETF"'
        ),
    )
    monkeypatch.setattr(
        astock,
        "search_stocks",
        lambda q, limit=10: [
            {"code": "600519", "name": "贵州茅台", "pinyin": "gzmt"}
        ],
    )
    astock._INSTRUMENT_SEARCH_CACHE.clear()

    hits = astock.search_instruments("中韩半导体", limit=5)

    assert hits == [
        {
            "code": "513310",
            "name": "中韩半导体ETF",
            "pinyin": "zhbdt",
            "type": "QDII-ETF",
        },
        {
            "code": "600519",
            "name": "贵州茅台",
            "pinyin": "gzmt",
            "type": "GP-A",
        },
    ]


def test_stock_kline_prefers_tencent(monkeypatch):
    expected = {"keys": ["time"], "rows": [{"time": "2026-08-14"}]}
    monkeypatch.setattr(astock, "tencent_kline_with_ma", lambda code: expected)
    monkeypatch.setattr(
        astock,
        "baidu_kline_with_ma",
        lambda code: (_ for _ in ()).throw(AssertionError("Baidu should not be called")),
    )

    assert astock.stock_kline_with_ma("600519") == expected


def test_stock_kline_falls_back_to_baidu(monkeypatch):
    expected = {"keys": ["time"], "rows": [{"time": "2026-08-14"}]}
    monkeypatch.setattr(astock, "tencent_kline_with_ma", lambda code: {"keys": [], "rows": []})
    monkeypatch.setattr(astock, "baidu_kline_with_ma", lambda code: expected)

    assert astock.stock_kline_with_ma("600519") == expected
