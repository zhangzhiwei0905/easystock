"""行业板块资金流上游字段映射测试，不访问网络。"""


class _Resp:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def test_industry_fund_snapshot_maps_all_order_sizes(monkeypatch):
    from services import astock

    payload = {"data": {"diff": {
        "0": {
            "f12": "BK0477", "f14": "证券Ⅱ", "f3": 1.25,
            "f62": 120000000, "f66": 70000000, "f72": 50000000,
            "f78": -20000000, "f84": -100000000,
            "f124": 1786669800, "f140": "中信证券",
        }
    }}}
    seen = {}

    def fake_get(url, params=None, **kwargs):
        seen["url"] = url
        seen["params"] = params
        return _Resp(payload)

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_industry_fund_snapshot()

    assert rows == [{
        "code": "BK0477", "name": "证券Ⅱ", "change_pct": 1.25,
        "main_net": 120000000.0, "super_net": 70000000.0,
        "large_net": 50000000.0, "mid_net": -20000000.0,
        "small_net": -100000000.0, "leader": "中信证券",
        "source_time": 1786669800,
    }]
    assert seen["url"].endswith("/api/qt/clist/get")
    assert "push2delay.eastmoney.com" in seen["url"]
    assert seen["params"]["fs"] == "m:90+s:4"
    assert seen["params"]["pz"] == "100"
    assert seen["params"]["fid"] == "f62"
    assert "f124" in seen["params"]["fields"]


def test_industry_fund_snapshot_skips_bad_rows_and_tolerates_failure(monkeypatch):
    from services import astock

    monkeypatch.setattr(
        astock,
        "em_get",
        lambda *args, **kwargs: _Resp({"data": {"diff": [
            {"f12": "", "f14": "无代码", "f62": 1},
            {"f12": "BK1", "f14": "无金额", "f62": "-"},
        ]}}),
    )
    assert astock.eastmoney_industry_fund_snapshot() == []

    monkeypatch.setattr(astock, "em_get", lambda *args, **kwargs: (_ for _ in ()).throw(OSError()))
    assert astock.eastmoney_industry_fund_snapshot() == []


def test_industry_fund_snapshot_accepts_list_envelope(monkeypatch):
    from services import astock

    monkeypatch.setattr(
        astock,
        "em_get",
        lambda *args, **kwargs: _Resp({"data": {"diff": [
            {"f12": "BK2", "f14": "银行", "f62": 0, "f3": "-"},
        ]}}),
    )
    rows = astock.eastmoney_industry_fund_snapshot()
    assert rows[0]["code"] == "BK2"
    assert rows[0]["main_net"] == 0
    assert rows[0]["change_pct"] is None


def test_industry_fund_snapshot_paginates_complete_cross_section(monkeypatch):
    from services import astock

    calls = []

    def fake_get(url, params=None, **kwargs):
        page = int(params["pn"])
        calls.append(page)
        size = 100 if page == 1 else 50
        start = (page - 1) * 100
        diff = [{"f12": f"BK{i:04d}", "f14": f"行业{i}", "f62": i,
                 "f124": 1786687500} for i in range(start, start + size)]
        return _Resp({"data": {"total": 150, "diff": diff}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_industry_fund_snapshot()
    assert calls == [1, 2]
    assert len(rows) == 150
    assert rows[-1]["code"] == "BK0149"


def test_industry_fund_snapshot_rejects_partial_pagination(monkeypatch):
    from services import astock

    def fake_get(url, params=None, **kwargs):
        if params["pn"] == "2":
            raise OSError("connection reset")
        diff = [{"f12": f"BK{i:04d}", "f14": f"行业{i}", "f62": i}
                for i in range(100)]
        return _Resp({"data": {"total": 150, "diff": diff}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    assert astock.eastmoney_industry_fund_snapshot() == []


def test_industry_fund_snapshot_falls_back_to_default_push2(monkeypatch):
    from services import astock

    calls = []

    def fake_get(url, params=None, **kwargs):
        calls.append(url)
        if "push2delay" in url:
            raise OSError("delay node unavailable")
        return _Resp({"data": {"total": 1, "diff": [
            {"f12": "BK1", "f14": "电子", "f62": 1, "f124": 1786687500},
        ]}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_industry_fund_snapshot()
    assert rows[0]["name"] == "电子"
    assert "push2delay.eastmoney.com" in calls[0]
    assert "push2delay.eastmoney.com" in calls[1]
    assert "push2.eastmoney.com" in calls[2]


def test_industry_fund_snapshot_retries_preferred_node(monkeypatch):
    from services import astock

    calls = []

    def fake_get(url, params=None, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("temporary disconnect")
        return _Resp({"data": {"total": 1, "diff": [
            {"f12": "BK1", "f14": "电子", "f62": 1, "f124": 1786687500},
        ]}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_industry_fund_snapshot()
    assert rows[0]["name"] == "电子"
    assert len(calls) == 2
    assert all("push2delay.eastmoney.com" in url for url in calls)


def test_board_fund_top_maps_sorts_and_caps(monkeypatch):
    from services import astock

    payload = {"data": {"diff": [
        {"f12": "000002", "f14": "万科A", "f62": 0, "f2": 8.1,
         "f3": "-", "f124": 1786687500},
        {"f12": "000001", "f14": "平安银行", "f62": 200, "f2": 11.6,
         "f3": 1.2, "f124": 1786687500},
        {"f12": "", "f14": "坏行", "f62": 300},
    ]}}
    seen = {}

    def fake_get(url, params=None, **kwargs):
        seen["url"] = url
        seen["params"] = dict(params)
        return _Resp(payload)

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_board_fund_top("bk0475", limit=10)

    assert [row["code"] for row in rows] == ["000001", "000002"]
    assert rows[0]["main_net"] == 200.0
    assert rows[1]["main_net"] == 0.0
    assert rows[1]["change_pct"] is None
    assert seen["params"]["fs"] == "b:BK0475"
    assert seen["params"]["fid"] == "f62"
    assert seen["params"]["pz"] == "10"


def test_board_fund_top_validates_code_and_falls_back(monkeypatch):
    from services import astock

    assert astock.eastmoney_board_fund_top("行业") == []
    calls = []

    def fake_get(url, params=None, **kwargs):
        calls.append(url)
        if "push2delay" in url:
            raise OSError("delay unavailable")
        return _Resp({"data": {"diff": [
            {"f12": "600000", "f14": "浦发银行", "f62": 1, "f124": 1786687500},
        ]}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_board_fund_top("BK0475")
    assert rows[0]["name"] == "浦发银行"
    assert len(calls) == 3
    assert "push2.eastmoney.com" in calls[-1]


def test_tencent_intraday_minutes_maps_date_and_points(monkeypatch):
    from services import astock

    seen = {}

    def fake_get(url, params=None, **kwargs):
        seen["params"] = params
        return _Resp({"data": {"sz000001": {"data": {
            "date": "20260831",
            "data": ["0930 11.64 100 1000", "0931 11.66 200 2000", "bad"],
        }}}})

    monkeypatch.setattr(astock.requests, "get", fake_get)
    result = astock.tencent_intraday_minutes("000001")
    assert seen["params"] == {"code": "sz000001"}
    assert result == {
        "date": "2026-08-31",
        "points": [{"time": "09:30", "price": 11.64}, {"time": "09:31", "price": 11.66}],
    }


def test_tencent_intraday_minutes_tolerates_bad_payload(monkeypatch):
    from services import astock

    monkeypatch.setattr(astock.requests, "get", lambda *args, **kwargs: _Resp({"data": {}}))
    assert astock.tencent_intraday_minutes("000001") == {}
    assert astock.tencent_intraday_minutes("bad") == {}
