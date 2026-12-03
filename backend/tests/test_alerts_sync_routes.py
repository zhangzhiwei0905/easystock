"""持仓同步接口：鉴权、用户隔离、幂等和无 Bark 副作用。"""
from __future__ import annotations

from services import alerts, auth, bark, db, portfolio

DAY = "2026-11-11"


def _add_holding(user_id: int, code: str, name: str) -> None:
    portfolio.init_db()
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
            (user_id, code, name, 10.0, 100),
        )


def _suggest_ok(code: str, **_):
    base = 10.0 if code == "000001" else 20.0
    return {
        "ok": True,
        "code": code,
        "s1": base,
        "s2": base - 0.3,
        "ma5": base - 0.5,
        "buy_zone": [base - 0.2, base],
    }


def test_sync_holdings_route_auth_user_scope_idempotence_and_no_bark(monkeypatch):
    from fastapi.testclient import TestClient

    import main

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)

    def unexpected_push(*args, **kwargs):
        raise AssertionError("持仓同步不得发送 Bark")

    monkeypatch.setattr(bark, "send_bark", unexpected_push)

    with TestClient(main.app) as client:
        token1 = client.post(
            "/api/auth/register",
            json={"username": "sync_one", "password": "secret1"},
        ).json()["token"]
        token2 = client.post(
            "/api/auth/register",
            json={"username": "sync_two", "password": "secret1"},
        ).json()["token"]
        uid1 = auth.verify_credentials("sync_one", "secret1")
        uid2 = auth.verify_credentials("sync_two", "secret1")
        _add_holding(uid1, "000001", "平安银行")
        _add_holding(uid2, "600519", "贵州茅台")
        from services import admin as admin_service
        admin_token = admin_service.create_admin_session()
        h1 = {"Authorization": f"Bearer {token1}", "X-Admin-Token": admin_token}
        h2 = {"Authorization": f"Bearer {token2}", "X-Admin-Token": admin_token}

        assert client.post(
            "/api/alerts/sync-holdings", params={"date": DAY}).status_code == 401

        first = client.post(
            "/api/alerts/sync-holdings", params={"date": DAY}, headers=h1)
        second = client.post(
            "/api/alerts/sync-holdings", params={"date": DAY}, headers=h1)
        other = client.post(
            "/api/alerts/sync-holdings", params={"date": DAY}, headers=h2)

        assert first.status_code == 200
        assert first.json()["holdings"] == 1 and first.json()["inserted"] == 5
        assert second.status_code == 200 and second.json()["inserted"] == 0
        assert other.status_code == 200 and other.json()["inserted"] == 5

        assert {r["code"] for r in alerts.get_rules(DAY, user_id=uid1)} == {"000001"}
        assert {r["code"] for r in alerts.get_rules(DAY, user_id=uid2)} == {"600519"}
        assert len(alerts.get_rules(DAY, user_id=uid1)) == 5
        assert len(alerts.get_rules(DAY, user_id=uid2)) == 5

        bad_date = client.post(
            "/api/alerts/sync-holdings", params={"date": "2026/11/11"}, headers=h1)
        assert bad_date.status_code == 400


def test_rules_route_returns_plans_and_open_fields_for_current_user(monkeypatch):
    from fastapi.testclient import TestClient

    import main

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)
    monkeypatch.setattr(alerts, "quotes_snapshot", lambda codes: {
        code: {
            "name": "平安银行" if code == "000001" else "贵州茅台",
            "price": 9.95 if code == "000001" else 20.2,
            "change_pct": 1.2,
            "open": 9.9 if code == "000001" else 20.0,
            "last_close": 9.8 if code == "000001" else 20.0,
            "quote_time": "20261111101500",
        }
        for code in codes
    })

    with TestClient(main.app) as client:
        token = client.post(
            "/api/auth/register",
            json={"username": "plan_route", "password": "secret1"},
        ).json()["token"]
        other_token = client.post(
            "/api/auth/register",
            json={"username": "plan_route_other", "password": "secret1"},
        ).json()["token"]
        uid = auth.verify_credentials("plan_route", "secret1")
        other_uid = auth.verify_credentials("plan_route_other", "secret1")
        _add_holding(uid, "000001", "平安银行")
        _add_holding(other_uid, "600519", "贵州茅台")
        from services import admin as admin_service
        admin_token = admin_service.create_admin_session()
        headers = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}
        other_headers = {"Authorization": f"Bearer {other_token}", "X-Admin-Token": admin_token}
        assert client.post(
            "/api/alerts/sync-holdings", params={"date": DAY}, headers=headers
        ).status_code == 200
        assert client.post(
            "/api/alerts/sync-holdings", params={"date": DAY}, headers=other_headers
        ).status_code == 200

        response = client.get(
            "/api/alerts/rules", params={"date": DAY}, headers=headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["holding_count"] == 1
    assert payload["plans"][0]["code"] == "000001"
    assert payload["plans"][0]["role"] == "holding"
    assert "600519" not in payload["quotes"]
    assert "600519" not in {row["code"] for row in payload["rows"]}
    assert "600519" not in {plan["code"] for plan in payload["plans"]}
    quote = payload["quotes"]["000001"]
    assert quote["open"] == 9.9
    assert quote["last_close"] == 9.8
    assert quote["gap_pct"] == 1.02
