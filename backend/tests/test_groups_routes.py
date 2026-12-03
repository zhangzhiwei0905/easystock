from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


def _token(c, name):
    return c.post("/api/auth/register",
                  json={"username": name, "password": "secret1"}).json()["token"]


def test_groups_require_auth():
    with _client() as c:
        assert c.get("/api/groups").status_code == 401


def test_create_rename_delete_group(monkeypatch):
    from routers import groups as gr
    monkeypatch.setattr(gr.astock, "tencent_quote",
                        lambda codes: {c: {"name": f"股票{c}", "price": 10.0,
                                            "last_close": 9.5, "change_pct": 5.26}
                                       for c in codes})
    with _client() as c:
        t = _token(c, "user1")
        h = {"Authorization": f"Bearer {t}"}
        r = c.post("/api/groups", json={"name": "光通信自选"}, headers=h)
        assert r.status_code == 200
        gid = r.json()["id"]

        names = [g["name"] for g in c.get("/api/groups", headers=h).json()["groups"]]
        assert "光通信自选" in names
        assert "明日关注" not in names  # V1 下线明日关注，不再自动创建系统保留分组

        c.put(f"/api/groups/{gid}", json={"name": "改名后"}, headers=h)
        names = [g["name"] for g in c.get("/api/groups", headers=h).json()["groups"]]
        assert "改名后" in names

        c.delete(f"/api/groups/{gid}", headers=h)
        names = [g["name"] for g in c.get("/api/groups", headers=h).json()["groups"]]
        assert "改名后" not in names


def test_legacy_reserved_group_can_be_renamed_and_deleted():
    from services import auth, groups as groups_service
    with _client() as c:
        t = _token(c, "user2")
        h = {"Authorization": f"Bearer {t}"}
        uid = auth.verify_credentials("user2", "secret1")
        gid = groups_service.ensure_reserved_group(uid)
        assert c.put(f"/api/groups/{gid}", json={"name": "我的观察"}, headers=h).status_code == 200
        names = [g["name"] for g in c.get("/api/groups", headers=h).json()["groups"]]
        assert "我的观察" in names
        assert c.delete(f"/api/groups/{gid}", headers=h).status_code == 200
        assert c.get("/api/groups", headers=h).json()["groups"] == []


def test_add_stock_idempotent_and_quotes_and_membership(monkeypatch):
    from routers import groups as gr
    monkeypatch.setattr(gr.astock, "tencent_quote",
                        lambda codes: {c: {"name": "贵州茅台", "price": 1700.0,
                                            "last_close": 1680.0, "change_pct": 1.19}
                                       for c in codes})
    with _client() as c:
        t = _token(c, "user3")
        h = {"Authorization": f"Bearer {t}"}
        gid = c.post("/api/groups", json={"name": "自选"}, headers=h).json()["id"]

        c.post(f"/api/groups/{gid}/stocks", json={"code": "600519"}, headers=h)
        c.post(f"/api/groups/{gid}/stocks", json={"code": "sh600519"}, headers=h)  # 幂等

        quotes = c.get(f"/api/groups/{gid}/quotes", headers=h).json()
        assert len(quotes["rows"]) == 1
        assert quotes["rows"][0]["name"] == "贵州茅台"

        member = c.get("/api/groups/membership/600519", headers=h).json()
        assert member["group_ids"] == [gid]

        c.delete(f"/api/groups/{gid}/stocks/600519", headers=h)
        assert c.get(f"/api/groups/{gid}/quotes", headers=h).json()["rows"] == []


def test_groups_isolated_between_users_route_level():
    with _client() as c:
        t1 = _token(c, "user4")
        t2 = _token(c, "user5")
        gid = c.post("/api/groups", json={"name": "私有分组"},
                     headers={"Authorization": f"Bearer {t1}"}).json()["id"]
        r = c.get(f"/api/groups/{gid}/quotes", headers={"Authorization": f"Bearer {t2}"})
        assert r.status_code == 404
