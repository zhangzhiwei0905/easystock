from fastapi.testclient import TestClient

from services import auth, db  # noqa: F401


def _client():
    import main
    return TestClient(main.app)


def setup_function():
    # 触发建表（startup 在 TestClient 上下文里执行）
    pass


def test_register_then_me():
    with _client() as c:
        r = c.post("/api/auth/register", json={"username": "alice", "password": "secret1"})
        assert r.status_code == 200
        token = r.json()["token"]
        me = c.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200 and me.json()["username"] == "alice"


def test_duplicate_register_400():
    with _client() as c:
        c.post("/api/auth/register", json={"username": "bob", "password": "secret1"})
        r = c.post("/api/auth/register", json={"username": "bob", "password": "secret1"})
        assert r.status_code == 400


def test_login_ok_and_wrong():
    with _client() as c:
        c.post("/api/auth/register", json={"username": "carol", "password": "secret1"})
        ok = c.post("/api/auth/login", json={"username": "carol", "password": "secret1"})
        assert ok.status_code == 200 and ok.json()["token"]
        bad = c.post("/api/auth/login", json={"username": "carol", "password": "nope"})
        assert bad.status_code == 401


def test_me_requires_token():
    with _client() as c:
        assert c.get("/api/auth/me").status_code == 401


def test_logout_invalidates_token():
    with _client() as c:
        token = c.post("/api/auth/register",
                       json={"username": "dave", "password": "secret1"}).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        assert c.post("/api/auth/logout", headers=h).status_code == 200
        assert c.get("/api/auth/me", headers=h).status_code == 401
