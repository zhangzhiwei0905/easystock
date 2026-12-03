"""板块龙头页：清单结构与实时行情接口。"""
from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


def test_leaders_returns_sectors_with_board_tags():
    with _client() as c:
        r = c.get("/api/sector/leaders")
    assert r.status_code == 200
    sectors = r.json()["sectors"]
    assert len(sectors) >= 6
    names = [s["name"] for s in sectors]
    for wanted in ("光模块", "光通信", "CPO", "PCB", "存储芯片", "小金属"):
        assert wanted in names

    codes = set()
    for sec in sectors:
        assert sec["key"] and sec["desc"]
        for st in sec["stocks"]:
            assert st["code"] and st["name"] and st["note"]
            # 上市板标注：创业板/科创板 20%，主板 10%
            assert st["board"] in ("主板", "创业板", "科创板", "北交所")
            assert st["price_limit"] in (10, 20, 30)
            if st["board"] in ("创业板", "科创板"):
                assert st["price_limit"] == 20
            codes.add(st["code"])
    assert len(codes) >= 50


def test_leader_quotes_batches_all_codes(monkeypatch):
    from cache import clear_cache
    from routers import sector as sr

    clear_cache()
    calls: list[list[str]] = []

    def fake_quote(codes):
        calls.append(list(codes))
        return {c: {"name": f"股{c}", "price": 10.0, "change_pct": 1.0,
                    "quote_time": "2026/11/20 10:00:00"} for c in codes}

    monkeypatch.setattr(sr.astock, "tencent_quote", fake_quote)
    with _client() as c:
        r = c.get("/api/sector/leader-quotes")
    assert r.status_code == 200
    quotes = r.json()["quotes"]
    # 分片都 ≤40，且合并后覆盖全部去重代码
    assert all(len(x) <= 40 for x in calls)
    fetched = {c for chunk in calls for c in chunk}
    assert fetched == set(quotes.keys())
    assert len(fetched) >= 50
    assert quotes["300308"]["name"] == "股300308"

    # 第二次命中缓存：不再打上游
    before = len(calls)
    with _client() as c:
        c.get("/api/sector/leader-quotes")
    assert len(calls) == before
    clear_cache()
