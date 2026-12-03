"""涨停连板天梯路由测试。全部 stub 掉上游股池，不打网络。"""
from datetime import datetime

from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


def _clear_cache():
    from cache import clear_cache
    from routers import limitup as lu
    clear_cache()
    lu._last_good["payload"] = None


def _row(code, name, lbc, fbt, lbt, zbc=0, hybk="元件", p=10000, zdp=10.0):
    return {"c": code, "n": name, "lbc": lbc, "fbt": fbt, "lbt": lbt, "zbc": zbc,
            "hybk": hybk, "p": p, "zdp": zdp, "hs": 5.0, "amount": 1e8, "fund": 2e8}


# 2026-07-27 真实盘面的代表性行，用来锁住从参考图反推出来的两条展示规则
_REAL_ROWS = [
    _row("603221", "爱丽家居", 5, 92501, 92501, 0, "家居用品"),
    _row("002879", "长缆科技", 5, 93800, 134751, 1, "电网设备"),
    _row("301234", "五洲医疗", 4, 92500, 95548, 1, "医疗器械"),
    _row("000533", "顺钠股份", 3, 93027, 93412, 2, "电网设备"),
    _row("002080", "圣阳股份", 1, 93000, 93000, 0, "电池"),
    _row("000428", "华天酒店", 1, 93003, 130545, 1, "酒店餐饮"),
    _row("603716", "塞力医疗", 1, 93518, 93518, 0, "医药商业"),
]


def _stub(monkeypatch, zt_rows, trade_date="20260727", zb=0, dt=0):
    from routers import limitup as lu
    monkeypatch.setattr(lu.astock, "resolve_pool_trade_date",
                        lambda *a, **k: (trade_date, zt_rows) if zt_rows else ("", []))
    monkeypatch.setattr(
        lu.astock, "eastmoney_pool",
        lambda kind, date, **k: [{}] * (zb if kind == "zb" else dt if kind == "dt" else 0))
    monkeypatch.setattr(lu.astock, "tencent_index_quote",
                        lambda symbols: {"000001": {"code": "000001", "name": "上证指数",
                                                    "price": 3857.63, "last_close": 3858.25,
                                                    "change_amt": -0.62, "change_pct": -0.02}})


def test_seal_time_formats_hhmmss_to_hhmm():
    from routers.limitup import _fmt_seal_time
    assert _fmt_seal_time(93000) == "09:30"     # 需要补前导零
    assert _fmt_seal_time(92501) == "09:25"
    assert _fmt_seal_time(134751) == "13:47"
    assert _fmt_seal_time(100241) == "10:02"
    # 缺失值不能渲染成 00:00 这种看起来像真实封板时间的假数据
    assert _fmt_seal_time(0) == ""
    assert _fmt_seal_time(None) == ""
    assert _fmt_seal_time("") == ""


def test_yizi_needs_both_auction_seal_and_never_broken():
    """一字板 = 竞价封板(fbt<=93000) 且全天未炸(zbc==0)。

    只判 zbc==0 会把开盘后才封的票全算成一字板（首板里六成以上都没炸过）；
    只判 fbt 会把竞价封板但盘中炸开的五洲医疗算进去。两个条件缺一不可。
    """
    from routers.limitup import _stock
    by_name = {r["n"]: _stock(r) for r in _REAL_ROWS}
    assert by_name["爱丽家居"]["is_yizi"] is True      # fbt=92501 zbc=0
    assert by_name["圣阳股份"]["is_yizi"] is True      # fbt=93000 恰好在边界内
    assert by_name["五洲医疗"]["is_yizi"] is False     # 竞价封板但炸过 1 次
    assert by_name["华天酒店"]["is_yizi"] is False     # fbt=93003 已过竞价
    assert by_name["塞力医疗"]["is_yizi"] is False     # 没炸过但 09:35 才封


def test_stock_cell_uses_last_seal_time_not_first():
    """格子上的时间是最后封板时间 lbt，不是首次封板 fbt（对齐参考图）。"""
    from routers.limitup import _stock
    by_name = {r["n"]: _stock(r) for r in _REAL_ROWS}
    assert by_name["长缆科技"]["seal_time"] == "13:47"      # lbt=134751
    assert by_name["长缆科技"]["first_seal_time"] == "09:38"  # fbt=93800
    assert by_name["五洲医疗"]["seal_time"] == "09:55"


def test_missing_first_seal_time_is_not_yizi():
    """fbt 缺失或为 0 是「没拿到封板时间」，不能当成竞价封板。"""
    from routers.limitup import _stock
    assert _stock(_row("1", "无fbt", 1, 0, 93100, 0))["is_yizi"] is False
    row = _row("2", "缺fbt", 1, 0, 93100, 0)
    del row["fbt"]
    assert _stock(row)["is_yizi"] is False


def test_boards_normalized_so_shouban_never_splits(monkeypatch):
    """lbc 为 0 / 缺失都要归到首板，否则会出现两个都叫「首板」的层级。"""
    from routers import limitup as lu
    _clear_cache()
    zero = _row("000001", "零板", 0, 93100, 93100)
    missing = _row("000002", "缺板", 1, 93100, 93100)
    del missing["lbc"]
    _stub(monkeypatch, [zero, missing, _row("000003", "正常", 1, 93100, 93100)])
    with _client() as c:
        tiers = c.get("/api/limitup/ladder").json()["tiers"]
    assert [(t["boards"], t["label"], t["count"]) for t in tiers] == [(1, "首板", 3)]


def test_stock_cell_scales_raw_units():
    from routers.limitup import _stock
    s = _stock(_row("603221", "爱丽家居", 5, 92501, 92501, p=15400))
    assert s["price"] == 15.4          # p 是 ×1000 的整数
    assert s["seal_fund_yi"] == 2.0    # fund 单位是元 → 亿
    assert s["amount_yi"] == 1.0
    assert s["broken"] is False and s["broken_times"] == 0


def test_tiers_ordered_high_to_low_with_shouban_last(monkeypatch):
    _clear_cache()
    _stub(monkeypatch, _REAL_ROWS, zb=13, dt=6)
    with _client() as c:
        data = c.get("/api/limitup/ladder").json()
    assert [(t["label"], t["count"]) for t in data["tiers"]] == [
        ("5板", 2), ("4板", 1), ("3板", 1), ("首板", 3)]
    assert data["trade_date"] == "2026-07-27"
    assert data["weekday"] == "周一"
    assert data["is_today"] is False


def test_stocks_inside_tier_sorted_by_last_seal_time(monkeypatch):
    _clear_cache()
    _stub(monkeypatch, _REAL_ROWS)
    with _client() as c:
        data = c.get("/api/limitup/ladder").json()
    top = next(t for t in data["tiers"] if t["label"] == "5板")
    assert [s["name"] for s in top["stocks"]] == ["爱丽家居", "长缆科技"]
    shouban = next(t for t in data["tiers"] if t["label"] == "首板")
    assert [s["name"] for s in shouban["stocks"]] == ["圣阳股份", "塞力医疗", "华天酒店"]


def test_stats_and_seal_rate(monkeypatch):
    _clear_cache()
    _stub(monkeypatch, _REAL_ROWS, zb=13, dt=6)
    with _client() as c:
        stats = c.get("/api/limitup/ladder").json()["stats"]
    assert stats["limit_up"] == 7
    assert stats["consecutive"] == 4          # lbc>=2
    assert stats["broken"] == 13
    assert stats["limit_down"] == 6
    assert stats["seal_rate"] == 35.0         # 7 / (7+13)


def test_industries_counts_shouban_only_and_buckets_rest(monkeypatch):
    _clear_cache()
    rows = [_row(f"0000{i:02d}", f"股{i}", 1, 93100, 93100, hybk=f"行业{i % 10}")
            for i in range(20)]
    rows.append(_row("999999", "连板股", 3, 93100, 93100, hybk="连板行业"))
    _stub(monkeypatch, rows)
    with _client() as c:
        industries = c.get("/api/limitup/ladder").json()["industries"]
    assert [i["name"] for i in industries][-1] == "其他"
    assert len(industries) == 9                       # top 8 + 其他
    assert sum(i["count"] for i in industries) == 20  # 连板股不计入首板行业分布
    assert "连板行业" not in [i["name"] for i in industries]


def test_premarket_empty_pool_replay_runs_through_full_route(monkeypatch):
    """回放 2026-07-28 09:22 实际观察到的东财响应，贯通整条路由。

    盘后无法让上游把当天数据「变回空池」，所以不能在任意时刻重跑字面意义上的
    盘前网络场景。但 09:22 抓到的真实响应形态是：请求 07-28 → tc=0/pool=[]，
    请求 07-27 → tc=111/pool=[...]，且 qdate 对历史请求仍可能写 07-28（不可靠）。
    这里不 stub resolve_pool_trade_date / eastmoney_pool，而是在 HTTP 边界回放这两个
    原始信封，验证 FastAPI → 日期回退 → 东财信封解析 → 天梯分层整条链路。
    """
    from routers import limitup as lu

    _clear_cache()
    upstream_calls = []

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 7, 28, 9, 22)

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def json(self):
            return self.payload

    def replay_em_get(url, params=None, **kwargs):
        path = url.rsplit("/", 1)[-1]
        trade_date = params["date"]
        upstream_calls.append((path, trade_date))
        if path == "getTopicZTPool" and trade_date == "20260727":
            pool = _REAL_ROWS
        else:
            pool = []
        # qdate 按真实接口的反直觉行为写 07-28：resolver 必须信请求日期，不信它。
        return Resp({"data": {"tc": len(pool), "qdate": "20260728", "pool": pool}})

    monkeypatch.setattr(lu.astock, "datetime", FrozenDatetime)
    monkeypatch.setattr(lu, "datetime", FrozenDatetime)
    monkeypatch.setattr(lu.astock, "em_get", replay_em_get)
    monkeypatch.setattr(lu.astock, "tencent_index_quote", lambda symbols: {})

    with _client() as c:
        response = c.get("/api/limitup/ladder")
    assert response.status_code == 200
    data = response.json()

    assert data["trade_date"] == "2026-07-27"
    assert data["weekday"] == "周一"
    assert data["is_today"] is False
    assert [(t["label"], t["count"]) for t in data["tiers"]] == [
        ("5板", 2), ("4板", 1), ("3板", 1), ("首板", 3)]
    assert upstream_calls == [
        ("getTopicZTPool", "20260728"),  # 盘前空池
        ("getTopicZTPool", "20260727"),  # 回退命中
        ("getTopicZBPool", "20260727"),
        ("getTopicDTPool", "20260727"),
    ]


def test_empty_pool_is_not_cached_and_falls_back_to_last_good(monkeypatch):
    """上游返回空池时不能把空结果缓存住——否则整个 TTL 窗口内页面都是空的。
    已经有好数据时应该继续展示上一次的天梯，而不是把盘面清空。"""
    from routers import limitup as lu
    _clear_cache()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        return ("20260727", _REAL_ROWS) if calls["n"] == 1 else ("", [])

    monkeypatch.setattr(lu.astock, "resolve_pool_trade_date", lambda *a, **k: flaky())
    monkeypatch.setattr(lu.astock, "eastmoney_pool", lambda kind, date, **k: [])
    monkeypatch.setattr(lu.astock, "tencent_index_quote", lambda symbols: {})

    with _client() as c:
        first = c.get("/api/limitup/ladder").json()
        assert len(first["tiers"]) == 4
        from cache import clear_cache
        clear_cache()                      # 模拟 TTL 到期后重新拉取
        second = c.get("/api/limitup/ladder").json()
    assert calls["n"] == 2                 # 真的重新请求了
    assert len(second["tiers"]) == 4       # 空结果没有覆盖掉已有天梯
    assert second["trade_date"] == "2026-07-27"


def test_stale_fallback_recomputes_is_today(monkeypatch):
    """上一次的好数据被原样返回时，is_today 不能沿用当初构建时的值——
    进程跨过零点后会把昨天的盘面说成今天，前端的「非当日」提示条就不出现了。"""
    from cache import clear_cache
    from routers import limitup as lu
    _clear_cache()
    today = datetime.now().strftime("%Y%m%d")
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        return (today, _REAL_ROWS) if calls["n"] == 1 else ("", [])

    monkeypatch.setattr(lu.astock, "resolve_pool_trade_date", flaky)
    monkeypatch.setattr(lu.astock, "eastmoney_pool", lambda kind, date, **k: [])
    monkeypatch.setattr(lu.astock, "tencent_index_quote", lambda symbols: {})

    with _client() as c:
        assert c.get("/api/limitup/ladder").json()["is_today"] is True
        clear_cache()
        # 缓存里那份 payload 的 trade_date 还是"今天"，所以重算后仍是 True
        assert c.get("/api/limitup/ladder").json()["is_today"] is True
        # 手动把缓存的好数据改成一个旧日期，模拟进程跨天
        clear_cache()
        lu._last_good["payload"] = {**lu._last_good["payload"], "trade_date": "2020-01-02"}
        again = c.get("/api/limitup/ladder").json()
    assert again["trade_date"] == "2020-01-02"
    assert again["is_today"] is False


def test_empty_pool_with_no_history_returns_empty_board(monkeypatch):
    from routers import limitup as lu
    _clear_cache()
    monkeypatch.setattr(lu.astock, "resolve_pool_trade_date", lambda *a, **k: ("", []))
    monkeypatch.setattr(lu.astock, "eastmoney_pool", lambda kind, date, **k: [])
    monkeypatch.setattr(lu.astock, "tencent_index_quote", lambda symbols: {})
    with _client() as c:
        data = c.get("/api/limitup/ladder").json()
    assert data["tiers"] == []
    assert data["trade_date"] == ""
    assert data["stats"]["limit_up"] == 0
    assert data["stats"]["seal_rate"] is None


def test_secondary_counts_cached_separately_from_ladder(monkeypatch):
    """炸板/跌停池单独缓存、周期比天梯长。

    em_get 全局串行（2.5s 一次），而前端 60s 轮询 > 天梯 30s 缓存，等于每次轮询
    都是一次 cache miss。把这两个只喂统计条的池子拆出去用更长的 TTL，稳定态下
    每次刷新只占 1 次 em_get 而不是 3 次。
    """
    from config import TTL_BOARD, TTL_INTRADAY
    from routers import limitup as lu
    _clear_cache()
    assert TTL_INTRADAY > TTL_BOARD, "拆出去的意义就在于缓存更久"

    calls = {"zb": 0, "dt": 0}

    def counting_pool(kind, date, **k):
        calls[kind] += 1
        return [{}] * (13 if kind == "zb" else 6)

    monkeypatch.setattr(lu.astock, "eastmoney_pool", counting_pool)
    assert lu._secondary_counts("20260727") == (13, 6)
    assert lu._secondary_counts("20260727") == (13, 6)
    assert calls == {"zb": 1, "dt": 1}      # 第二次没有再打上游

    lu._secondary_counts("20260724")        # 换交易日要重新拉
    assert calls == {"zb": 2, "dt": 2}


def test_response_is_cached_within_ttl(monkeypatch):
    from routers import limitup as lu
    _clear_cache()
    calls = {"n": 0}

    def counting(*a, **k):
        calls["n"] += 1
        return ("20260727", _REAL_ROWS)

    monkeypatch.setattr(lu.astock, "resolve_pool_trade_date", counting)
    monkeypatch.setattr(lu.astock, "eastmoney_pool", lambda kind, date, **k: [])
    monkeypatch.setattr(lu.astock, "tencent_index_quote", lambda symbols: {})
    with _client() as c:
        c.get("/api/limitup/ladder")
        c.get("/api/limitup/ladder")
    assert calls["n"] == 1
