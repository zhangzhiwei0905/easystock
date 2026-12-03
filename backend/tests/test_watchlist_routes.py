from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


def _token(c, name):
    return c.post("/api/auth/register",
                  json={"username": name, "password": "secret1"}).json()["token"]


SAMPLE_KLINE = {
    "rows": [
        {"close": "10.0", "high": "10.5", "low": "9.5"},
        {"close": "10.2", "high": "10.6", "low": "9.8", "ma5avgprice": "10.1",
         "ma10avgprice": "9.9", "ma20avgprice": "9.5"},
    ]
}


def test_watchlist_and_agent_routes_retired():
    with _client() as c:
        t = _token(c, "user_u1")
        h = {"Authorization": f"Bearer {t}"}
        assert c.get("/api/watchlist", headers=h).status_code == 404
        assert c.post("/api/watchlist/600519/analyze", headers=h).status_code == 404
        assert c.post("/api/watchlist/analyze-all", headers=h).status_code == 404
        assert c.get("/api/agent/status").status_code == 404
        assert c.post("/api/agent/conversations").status_code == 404
