from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


def _clear_cache():
    from routers import discover as dr
    dr._board_index_cache["data"] = []
    dr._board_index_cache["ts"] = 0.0
    dr._ai_stock_cache.clear()


def test_board_search_direct_match(monkeypatch):
    from routers import discover as dr
    _clear_cache()
    monkeypatch.setattr(dr.astock, "eastmoney_board_index",
                        lambda: [{"code": "BK1", "name": "光通信", "change_pct": 3.2},
                                 {"code": "BK2", "name": "光伏设备", "change_pct": -1.1}])
    with _client() as c:
        r = c.get("/api/discover/boards?q=光通信")
        assert r.status_code == 200
        data = r.json()
        assert data["matched_by"] == "direct"
        assert data["boards"] == [{"code": "BK1", "name": "光通信", "change_pct": 3.2}]


def test_board_search_ai_fallback_when_no_direct_match(monkeypatch):
    from routers import discover as dr
    _clear_cache()
    monkeypatch.setattr(dr.astock, "eastmoney_board_index",
                        lambda: [{"code": "BK3", "name": "光模块", "change_pct": 5.0}])
    monkeypatch.setattr(dr, "expand_board_keywords", lambda q: ["光模块"])
    with _client() as c:
        r = c.get("/api/discover/boards?q=光通信设备制造")
        data = r.json()
        assert data["matched_by"] == "ai_expand"
        assert data["boards"][0]["code"] == "BK3"


def test_board_search_no_match_returns_empty(monkeypatch):
    from routers import discover as dr
    _clear_cache()
    monkeypatch.setattr(dr.astock, "eastmoney_board_index", lambda: [])
    monkeypatch.setattr(dr, "expand_board_keywords", lambda q: [])
    monkeypatch.setattr(dr, "recommend_stocks_for_theme", lambda q: [])
    with _client() as c:
        r = c.get("/api/discover/boards?q=不存在的板块名")
        assert r.json() == {"boards": [], "matched_by": "none"}


def test_board_search_ai_direct_fallback_when_no_board_matches(monkeypatch):
    """官方板块名单直接匹配、关键词扩展匹配都落空时（含东财板块接口本身不可用
    导致 index 为空的情况），应该兜底到 DeepSeek 直接推荐个股。"""
    from routers import discover as dr
    _clear_cache()
    monkeypatch.setattr(dr.astock, "eastmoney_board_index", lambda: [])
    monkeypatch.setattr(dr, "expand_board_keywords", lambda q: [])
    monkeypatch.setattr(
        dr, "recommend_stocks_for_theme",
        lambda q: [{"code": "600501", "name": "航天动力"}])
    with _client() as c:
        r = c.get("/api/discover/boards?q=玻璃基板")
        data = r.json()
        assert data["matched_by"] == "ai_direct"
        assert len(data["boards"]) == 1
        assert data["boards"][0]["code"] == "ai:玻璃基板"


def test_board_stocks_ai_direct_recommends_and_merges_quote(monkeypatch):
    """点开 DeepSeek 兜底 tab（code 以 ai: 开头）时，重新拿推荐个股并用腾讯
    接口补实时行情——不再依赖东财成分股接口。"""
    from routers import discover as dr
    _clear_cache()
    monkeypatch.setattr(
        dr, "recommend_stocks_for_theme",
        lambda q: [{"code": "600501", "name": "航天动力"}])
    monkeypatch.setattr(
        dr.astock, "tencent_quote",
        lambda codes: {"600501": {"name": "航天动力", "price": 12.3,
                                   "last_close": 12.0, "change_pct": 2.5}})
    with _client() as c:
        r = c.get("/api/discover/board/ai:玻璃基板/stocks")
        rows = r.json()["rows"]
        assert rows == [{"code": "600501", "name": "航天动力", "price": 12.3,
                         "last_close": 12.0, "change_pct": 2.5}]


def test_ai_stock_recommendation_cached_across_boards_and_stocks_calls(monkeypatch):
    """同一个搜索词，/boards 判断要不要显示兜底 tab、和随后点开 tab 请求
    /board/{code}/stocks，不应该对 DeepSeek 重复调用两次。"""
    from routers import discover as dr
    _clear_cache()
    monkeypatch.setattr(dr.astock, "eastmoney_board_index", lambda: [])
    monkeypatch.setattr(dr, "expand_board_keywords", lambda q: [])
    calls = {"n": 0}

    def fake_recommend(q):
        calls["n"] += 1
        return [{"code": "600501", "name": "航天动力"}]

    monkeypatch.setattr(dr, "recommend_stocks_for_theme", fake_recommend)
    monkeypatch.setattr(
        dr.astock, "tencent_quote",
        lambda codes: {"600501": {"name": "航天动力", "price": 12.3,
                                   "last_close": 12.0, "change_pct": 2.5}})
    with _client() as c:
        c.get("/api/discover/boards?q=玻璃基板")
        c.get("/api/discover/board/ai:玻璃基板/stocks")
    assert calls["n"] == 1


def test_board_index_fetch_failure_is_not_cached(monkeypatch):
    """东财接口偶发失败返回空列表时，不能把这次空结果缓存住——
    否则接下来一小时内即使网络恢复，所有搜索也会一直误判为"未找到"。"""
    from routers import discover as dr
    _clear_cache()
    calls = {"n": 0}

    def flaky_index():
        calls["n"] += 1
        if calls["n"] == 1:
            return []  # 第一次模拟网络失败/风控，返回空
        return [{"code": "BK1", "name": "光通信", "change_pct": 3.2}]

    monkeypatch.setattr(dr.astock, "eastmoney_board_index", flaky_index)
    monkeypatch.setattr(dr, "expand_board_keywords", lambda q: [])
    monkeypatch.setattr(dr, "recommend_stocks_for_theme", lambda q: [])
    with _client() as c:
        first = c.get("/api/discover/boards?q=光通信").json()
        assert first["boards"] == []
        second = c.get("/api/discover/boards?q=光通信").json()
        assert second["boards"] == [{"code": "BK1", "name": "光通信", "change_pct": 3.2}]
    assert calls["n"] == 2  # 第二次请求真的重新拉取了，没有复用第一次的空缓存


def test_board_stocks_merges_realtime_quote(monkeypatch):
    from routers import discover as dr
    monkeypatch.setattr(dr.astock, "eastmoney_board_constituents",
                        lambda code: [{"code": "600519", "name": "贵州茅台"}])
    monkeypatch.setattr(dr.astock, "tencent_quote",
                        lambda codes: {"600519": {"name": "贵州茅台", "price": 1700.0,
                                                    "last_close": 1680.0, "change_pct": 1.19}})
    with _client() as c:
        r = c.get("/api/discover/board/BK1/stocks")
        rows = r.json()["rows"]
        assert rows == [{"code": "600519", "name": "贵州茅台", "price": 1700.0,
                         "last_close": 1680.0, "change_pct": 1.19}]
