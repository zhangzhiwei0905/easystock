"""东财股池取数 + 交易日回退的测试。不打网络，em_get 全部 stub。"""
from datetime import datetime


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def test_pool_parses_envelope(monkeypatch):
    from services import astock
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=15, **kw):
        seen["url"] = url
        seen["params"] = params
        return _Resp({"data": {"tc": 1, "qdate": "20260728",
                               "pool": [{"c": "603221", "n": "爱丽家居"}]}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_pool("zt", "20260727")
    assert rows == [{"c": "603221", "n": "爱丽家居"}]
    assert seen["url"].endswith("/getTopicZTPool")
    # 三个池子的 dpt 都必须是 wz.ztzt，传 wz.zbgc/wz.dtgc 会拿到空信封
    assert seen["params"]["dpt"] == "wz.ztzt"
    assert seen["params"]["date"] == "20260727"
    assert seen["params"]["sort"] == "fbt:asc"


def test_industry_comparison_maps_five_day_change_and_placeholders(monkeypatch):
    from services import astock
    seen = {}

    def fake_get(url, params=None, **kw):
        seen["fields"] = params["fields"]
        return _Resp({"data": {"diff": [
            {"f12": "BK0428", "f14": "电力行业", "f3": "1.25", "f109": "3.50",
             "f104": 20, "f105": 8, "f140": "示例公司", "f136": "2.1"},
            {"f12": "BK0002", "f14": "无数据行业", "f3": "-", "f109": "-"},
        ]}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    result = astock.industry_comparison(top_n=2)
    assert "f109" in seen["fields"]
    assert result["top"][0]["change_5d_pct"] == 3.5
    assert result["top"][0]["change_pct"] == 1.25
    assert result["top"][1]["change_5d_pct"] is None
    assert result["top"][1]["change_pct"] is None


def test_pool_endpoints_per_kind(monkeypatch):
    from services import astock
    seen = []

    def fake_get(url, params=None, **kw):
        seen.append((url.rsplit("/", 1)[-1], params["sort"]))
        return _Resp({"data": {"pool": []}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    for kind in ("zt", "zb", "dt"):
        astock.eastmoney_pool(kind, "20260727")
    assert seen == [("getTopicZTPool", "fbt:asc"),
                    ("getTopicZBPool", "fbt:asc"),
                    ("getTopicDTPool", "fund:asc")]


def test_pool_tolerates_unknown_kind_and_blank_date(monkeypatch):
    from services import astock
    called = {"n": 0}

    def fake_get(*a, **k):
        called["n"] += 1
        return _Resp({"data": {"pool": []}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    assert astock.eastmoney_pool("nope", "20260727") == []
    assert astock.eastmoney_pool("zt", "") == []
    assert called["n"] == 0  # 参数不合法时不该浪费一次限流请求


def test_pool_returns_empty_on_null_data_and_exception(monkeypatch):
    from services import astock
    monkeypatch.setattr(astock, "em_get", lambda *a, **k: _Resp({"data": None}))
    assert astock.eastmoney_pool("zt", "20260727") == []

    def boom(*a, **k):
        raise OSError("connection reset")

    monkeypatch.setattr(astock, "em_get", boom)
    assert astock.eastmoney_pool("zt", "20260727") == []


def test_trade_date_falls_back_to_previous_day_when_today_empty(monkeypatch):
    """盘前今天的池子是空的，要回退到最近有数据的交易日，否则页面一直空着。"""
    from services import astock
    # 2026-07-28 是周二，前一个交易日是周一 07-27
    monkeypatch.setattr(astock, "eastmoney_pool",
                        lambda kind, date, **k:
                        [{"c": "1"}] if date == "20260727" else [])
    date, rows = _resolve_at(monkeypatch, astock, datetime(2026, 7, 28, 9, 22))
    assert date == "20260727"
    assert rows == [{"c": "1"}]


def test_trade_date_skips_weekend_without_requests(monkeypatch):
    """周末不该浪费 em_get 的 2.5s 配额去试探，本地直接跳过。"""
    from services import astock
    probed = []

    def fake_pool(kind, date, **k):
        probed.append(date)
        return [{"c": "1"}] if date == "20260724" else []

    monkeypatch.setattr(astock, "eastmoney_pool", fake_pool)
    # 2026-07-26 是周日
    date, rows = _resolve_at(monkeypatch, astock, datetime(2026, 7, 26, 10, 0))
    assert date == "20260724"          # 回退到周五
    assert probed == ["20260724"]      # 周日/周六一次请求都没发


def test_trade_date_spans_national_day_long_holiday(monkeypatch):
    """回退窗口必须跨得过 A 股最长连续休市（国庆/春节能连休 8~9 天）。

    2026 国庆假设休 10-01~10-08，最后一个交易日是 09-30。用户在假期最后一天
    10-08 打开页面时，往前数 7 个日历天只到 10-02，够不到 09-30 —— 早期实现
    max_back=7 就会在这里返回空看板。
    """
    from services import astock
    probed = []

    def fake_pool(kind, date, **k):
        probed.append(date)
        return [{"c": "1"}] if date == "20260930" else []

    monkeypatch.setattr(astock, "eastmoney_pool", fake_pool)
    date, rows = _resolve_at(monkeypatch, astock, datetime(2026, 10, 8, 10, 0))
    assert date == "20260930", f"没回退到 09-30，实际探测了 {probed}"
    assert rows == [{"c": "1"}]
    # 10-03/04 是周末，不该浪费 em_get 配额
    assert "20261003" not in probed and "20261004" not in probed


def test_trade_date_gives_up_after_max_back(monkeypatch):
    from services import astock
    monkeypatch.setattr(astock, "eastmoney_pool", lambda kind, date, **k: [])
    date, rows = _resolve_at(monkeypatch, astock, datetime(2026, 7, 28, 9, 22))
    assert (date, rows) == ("", [])


def _resolve_at(monkeypatch, astock, now):
    """把 resolve_pool_trade_date 里的 now 固定住再调用。"""
    class _FixedDatetime(astock.datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(astock, "datetime", _FixedDatetime)
    return astock.resolve_pool_trade_date()


def test_index_quote_keys_by_bare_code(monkeypatch):
    """上证指数不能走 tencent_quote：get_prefix('000001') 会判成深市。"""
    from services import astock

    # 腾讯行情报文按下标取值，逐位构造避免手写 ~ 串数错位置
    fields = ["0"] * 88
    fields[1], fields[2] = "上证指数", "000001"
    fields[3], fields[4] = "3857.63", "3858.25"
    fields[31], fields[32] = "-0.62", "-0.02"

    class _R:
        encoding = "gbk"
        text = 'v_sh000001="' + "~".join(fields) + '";'

    monkeypatch.setattr(astock.requests, "get", lambda *a, **k: _R())
    q = astock.tencent_index_quote(["sh000001"])
    assert q["000001"]["name"] == "上证指数"
    assert q["000001"]["price"] == 3857.63
    assert q["000001"]["change_amt"] == -0.62
    assert q["000001"]["change_pct"] == -0.02


def test_index_quote_empty_input_skips_request(monkeypatch):
    from services import astock

    def boom(*a, **k):
        raise AssertionError("不该发请求")

    monkeypatch.setattr(astock.requests, "get", boom)
    assert astock.tencent_index_quote([]) == {}


def test_us_index_quote_parses_and_lowercases_keys(monkeypatch):
    """美股指数：字段布局与 A 股一致，返回 key 统一小写并带美东收盘时间。"""
    from services import astock

    fields = ["0"] * 73
    fields[1], fields[2] = "纳斯达克100", ".NDX"
    fields[3], fields[4] = "29644.17", "29446.98"
    fields[30] = "2026-09-18 17:15:59"
    fields[31], fields[32] = "197.19", "0.67"

    class _R:
        encoding = "gbk"
        text = 'v_usNDX="' + "~".join(fields) + '";'

    monkeypatch.setattr(astock.requests, "get", lambda *a, **k: _R())
    q = astock.tencent_us_index(["usNDX"])
    assert q["usndx"]["name"] == "纳斯达克100"
    assert q["usndx"]["price"] == 29644.17
    assert q["usndx"]["change_amt"] == 197.19
    assert q["usndx"]["change_pct"] == 0.67
    assert q["usndx"]["quote_time"] == "2026-09-18 17:15:59"


def test_us_index_quote_skips_non_us_and_failed_requests(monkeypatch):
    """非 us 前缀符号不发请求；上游异常返回空结构。"""
    from services import astock

    called = []
    monkeypatch.setattr(astock.requests, "get", lambda *a, **k: called.append(a))
    assert astock.tencent_us_index(["sh000001", "600519"]) == {}
    assert called == []

    def boom(*a, **k):
        raise OSError("network down")

    monkeypatch.setattr(astock.requests, "get", boom)
    assert astock.tencent_us_index(["usNDX"]) == {}


def test_us_stock_quote_strips_exchange_suffix(monkeypatch):
    """美股个股：请求加 us 前缀，key 去掉 .OQ 交易所后缀。"""
    from services import astock

    fields = ["0"] * 73
    fields[1], fields[2] = "苹果", "AAPL.OQ"
    fields[3], fields[4] = "336.13", "337.00"
    fields[30] = "2026-09-18 16:00:02"
    fields[31], fields[32] = "-0.87", "-0.26"

    seen = {}

    class _R:
        encoding = "gbk"
        text = 'v_usAAPL="' + "~".join(fields) + '";'

    def fake_get(url, **k):
        seen["url"] = url
        return _R()

    monkeypatch.setattr(astock.requests, "get", fake_get)
    q = astock.tencent_us_stock(["aapl"])
    assert seen["url"].endswith("usAAPL")       # 请求符号必须大写拼 us 前缀
    assert q["AAPL"]["name"] == "苹果"
    assert q["AAPL"]["price"] == 336.13
    assert q["AAPL"]["change_pct"] == -0.26
    assert q["AAPL"]["quote_time"] == "2026-09-18 16:00:02"


def test_mixed_quote_dispatches_by_code_shape(monkeypatch):
    """A 股 6 位走 tencent_quote，字母代码走 tencent_us_stock，结果合并。"""
    from services import astock

    calls = []

    def fake_cn(codes):
        calls.append(("cn", codes))
        return {"600519": {"name": "贵州茅台", "price": 1500.0, "change_pct": 2.0}}

    def fake_us(symbols):
        calls.append(("us", symbols))
        return {"AAPL": {"name": "苹果", "price": 336.13, "change_pct": -0.26}}

    monkeypatch.setattr(astock, "tencent_quote", fake_cn)
    monkeypatch.setattr(astock, "tencent_us_stock", fake_us)

    q = astock.mixed_quote(["AAPL", "600519"])
    assert calls == [("cn", ["600519"]), ("us", ["AAPL"])]
    assert q["600519"]["change_pct"] == 2.0
    assert q["AAPL"]["change_pct"] == -0.26
