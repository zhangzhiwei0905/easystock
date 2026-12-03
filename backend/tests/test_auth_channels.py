"""多渠道注册、登录、账号绑定与通道探测测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient

import main
from services import admin as admin_service
from services import aliyun_sms, auth, db, email_otp, groups, linuxdo_oauth


def test_providers_endpoint(monkeypatch):
    with TestClient(main.app) as c:
        r0 = c.get("/api/auth/providers").json()
        assert r0["password"] is True
        assert r0["sms"] is False
        assert r0["email"] is False
        assert r0["linuxdo"] is False

        monkeypatch.setenv("OTP_DEV_ALLOW", "1")
        monkeypatch.setenv("LINUXDO_CLIENT_ID", "cid")
        monkeypatch.setenv("LINUXDO_CLIENT_SECRET", "csec")
        r1 = c.get("/api/auth/providers").json()
        assert r1["sms"] is True
        assert r1["email"] is True
        assert r1["linuxdo"] is True


def test_sms_dev_login_register_and_bind(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ALLOW", "1")
    with TestClient(main.app) as c:
        send_resp = c.post("/api/auth/sms/send", json={"phone": "13800138000"})
        assert send_resp.status_code == 200
        dev_code = send_resp.json()["dev_code"]
        assert send_resp.json()["registered"] is False

        login_resp = c.post(
            "/api/auth/sms/login",
            json={"phone": "13800138000", "code": dev_code},
        )
        assert login_resp.status_code == 200
        data = login_resp.json()
        assert data["is_new_user"] is True
        headers = {"Authorization": f"Bearer {data['token']}"}

        # 修改昵称 & 补设密码
        assert c.patch("/api/auth/profile", headers=headers, json={"display_name": "冰山观察员"}).status_code == 200
        assert c.post("/api/auth/password", headers=headers, json={"new_password": "newpw123"}).status_code == 200

        me = c.get("/api/auth/me", headers=headers).json()
        assert me["display_name"] == "冰山观察员"
        assert me["has_phone"] is True
        assert me["phone_masked"] == "138****8000"
        assert me["has_password"] is True

        # 已设密码且绑定手机号，支持手机号+密码直接登录
        pw_login = c.post("/api/auth/login", json={"username": "13800138000", "password": "newpw123"})
        assert pw_login.status_code == 200

        # 老账号密码注册后绑定另一个手机号
        reg = c.post("/api/auth/register", json={"username": "legacy_user", "password": "secret1"})
        legacy_headers = {"Authorization": f"Bearer {reg.json()['token']}"}
        b_send = c.post("/api/auth/sms/send", json={"phone": "13900139000", "purpose": "bind"})
        b_code = b_send.json()["dev_code"]
        bind_r = c.post(
            "/api/auth/bind/phone",
            headers=legacy_headers,
            json={"phone": "13900139000", "code": b_code},
        )
        assert bind_r.status_code == 200
        assert bind_r.json()["profile"]["has_phone"] is True


def test_email_otp_and_smtp_host_autodetect(monkeypatch):
    monkeypatch.setenv("SMTP_USER", "sender@163.com")
    monkeypatch.setenv("SMTP_PASSWORD", "authcode")
    sent_payload: list[tuple[str, str]] = []
    monkeypatch.setattr(
        email_otp,
        "_send_smtp_email",
        lambda to_email, code, purpose: sent_payload.append((to_email, code)),
    )

    with TestClient(main.app) as c:
        r = c.post("/api/auth/email/send", json={"email": "Trader@163.com"})
        assert r.status_code == 200
        assert "dev_code" not in r.json()
        assert len(sent_payload) == 1
        assert sent_payload[0][0] == "trader@163.com"
        code = sent_payload[0][1]

        # 输错验证码拦截，正确验证码一次登录
        bad = c.post("/api/auth/email/login", json={"email": "trader@163.com", "code": "000000"})
        assert bad.status_code == 401
        ok = c.post("/api/auth/email/login", json={"email": "trader@163.com", "code": code})
        assert ok.status_code == 200
        assert ok.json()["is_new_user"] is True

        # 验证已注册闭环与注册关闭限制：老邮箱不受影响，未注册新邮箱被拒绝
        admin_service.set_registration_enabled(False)
        blocked = c.post("/api/auth/email/send", json={"email": "newbie@gmail.com"})
        assert blocked.status_code == 403


def test_linuxdo_oauth_flow_and_ticket_exchange(monkeypatch):
    monkeypatch.setenv("LINUXDO_CLIENT_ID", "test_cid")
    monkeypatch.setenv("LINUXDO_CLIENT_SECRET", "test_csec")

    async def fake_fetch(code: str):
        assert code == "ld_code_123"
        return {
            "id": 9527,
            "username": "linus",
            "name": "Linus股友",
            "avatar_template": "/user_avatar/linus/{size}/1.png",
            "active": True,
            "silenced": False,
        }

    monkeypatch.setattr(linuxdo_oauth, "fetch_linuxdo_user", fake_fetch)

    with TestClient(main.app) as c:
        start = c.get("/api/auth/linuxdo/start", follow_redirects=False)
        assert start.status_code == 302
        loc = start.headers["location"]
        assert "https://connect.linux.do/oauth2/authorize" in loc
        state = loc.split("state=")[1].split("&")[0]

        cb = c.get(f"/api/auth/linuxdo/callback?code=ld_code_123&state={state}", follow_redirects=False)
        assert cb.status_code == 302
        cb_loc = cb.headers["location"]
        assert cb_loc.startswith("/auth/callback?") and "ticket=" in cb_loc
        ticket = cb_loc.split("ticket=")[1].split("&")[0]

        ex = c.post("/api/auth/oauth/exchange", json={"ticket": ticket})
        assert ex.status_code == 200
        assert ex.json()["display_name"] == "Linus股友"

        # ticket 一次性消费
        assert c.post("/api/auth/oauth/exchange", json={"ticket": ticket}).status_code == 401
        assert auth.find_user_by_linuxdo("9527") is not None


def test_sms_rpc_mock_verification(monkeypatch):
    monkeypatch.setenv("ALIYUN_PNS_KEY_ID", "kid")
    monkeypatch.setenv("ALIYUN_PNS_KEY_SECRET", "ksec")
    monkeypatch.setenv("ALIYUN_PNS_SIGN_NAME", "EasyStock")

    calls: list[str] = []

    async def fake_rpc(params: dict[str, str]) -> dict:
        calls.append(params["Action"])
        if params["Action"] == "SendSmsVerifyCode":
            return {"Code": "OK", "Model": {}}
        return {"Code": "OK", "Model": {"VerifyResult": "PASS"}}

    monkeypatch.setattr(aliyun_sms, "_aliyun_rpc", fake_rpc)

    with TestClient(main.app) as c:
        assert c.post("/api/auth/sms/send", json={"phone": "13700137000"}).status_code == 200
        login_r = c.post("/api/auth/sms/login", json={"phone": "13700137000", "code": "654321"})
        assert login_r.status_code == 200
        assert calls == ["SendSmsVerifyCode", "CheckSmsVerifyCode"]


def test_email_message_contains_rfc5322_headers():
    msg = email_otp.build_otp_message(
        to_email="user@gmail.com",
        code="123456",
        purpose="login",
        from_user="sender@163.com",
        from_name="EasyStock",
    )
    assert msg["Date"]
    assert msg["Message-ID"] and "@163.com>" in msg["Message-ID"]
    assert msg["Reply-To"] == "sender@163.com"
    assert msg["Auto-Submitted"] == "auto-generated"
    assert "sender@163.com" in msg["From"]


def test_user_is_admin_access_and_non_admin_rejected(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ALLOW", "1")
    with TestClient(main.app) as c:
        reg1 = c.post("/api/auth/register", json={"username": "admin_phone", "password": "secret1"}).json()
        reg2 = c.post("/api/auth/register", json={"username": "normal_user", "password": "secret1"}).json()

        u1 = auth.find_user_by_email("nope")  # 占位初始化确认
        assert u1 is None
        with auth.get_conn() as conn:
            uid1 = int(conn.execute("SELECT id FROM users WHERE username='admin_phone'").fetchone()["id"])
        auth.set_user_admin(uid1, True)

        h1 = {"Authorization": f"Bearer {reg1['token']}"}
        h2 = {"Authorization": f"Bearer {reg2['token']}"}
        assert c.get("/api/admin/me", headers=h1).status_code == 200
        assert c.get("/api/admin/overview", headers=h1).status_code == 200
        assert c.get("/api/admin/me", headers=h2).status_code == 401
        assert c.get("/api/auth/me", headers=h1).json()["is_admin"] is True
        assert c.get("/api/auth/me", headers=h2).json()["is_admin"] is False


def test_linuxdo_api_base_and_proxy_override(monkeypatch):
    import asyncio
    import httpx

    monkeypatch.setenv("LINUXDO_CLIENT_ID", "cid")
    monkeypatch.setenv("LINUXDO_CLIENT_SECRET", "csec")
    monkeypatch.setenv("LINUXDO_API_BASE", "https://relay.example.workers.dev/")
    monkeypatch.setenv("LINUXDO_PROXY", "http://127.0.0.1:7890")

    url = linuxdo_oauth.create_authorize_url()
    assert url.startswith("https://connect.linux.do/oauth2/authorize?")

    seen = {}

    class DummyResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class DummyClient:
        def __init__(self, **kwargs):
            seen["kwargs"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, u, data=None, headers=None):
            seen["token_url"] = u
            return DummyResp({"access_token": "tok_1"})

        async def get(self, u, headers=None):
            seen["user_url"] = u
            return DummyResp({"id": 1, "username": "u1"})

    monkeypatch.setattr(httpx, "AsyncClient", DummyClient)
    user = asyncio.run(linuxdo_oauth.fetch_linuxdo_user("code_x"))
    assert user["username"] == "u1"
    assert seen["token_url"] == "https://relay.example.workers.dev/oauth2/token"
    assert seen["user_url"] == "https://relay.example.workers.dev/api/user"
    assert (seen["kwargs"].get("proxy") or seen["kwargs"].get("proxies")) == "http://127.0.0.1:7890"


def test_password_login_disabled(monkeypatch):
    monkeypatch.setenv("PASSWORD_LOGIN_ENABLED", "0")
    with TestClient(main.app) as client:
        prov = client.get("/api/auth/providers")
        assert prov.status_code == 200
        assert prov.json()["password"] is False

        reg = client.post("/api/auth/register", json={"username": "u_disabled", "password": "pw"})
        assert reg.status_code == 403

        login = client.post("/api/auth/login", json={"username": "u_disabled", "password": "pw"})
        assert login.status_code == 403


def test_bind_linuxdo_merges_existing_account_into_phone_user(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ALLOW", "1")
    monkeypatch.setenv("LINUXDO_CLIENT_ID", "cid")
    monkeypatch.setenv("LINUXDO_CLIENT_SECRET", "csec")

    async def fake_fetch(code: str):
        return {
            "id": 7788,
            "username": "linus",
            "name": "Linus股友",
            "avatar_template": "/user_avatar/linus/{size}/1.png",
            "active": True,
            "silenced": False,
        }

    monkeypatch.setattr(linuxdo_oauth, "fetch_linuxdo_user", fake_fetch)

    with TestClient(main.app) as c:
        # 1. 手机账号 A（设管理员并添加持仓）
        s1 = c.post("/api/auth/sms/send", json={"phone": "13800138678"})
        l1 = c.post("/api/auth/sms/login", json={"phone": "13800138678", "code": s1.json()["dev_code"]})
        tok_a = l1.json()["token"]
        uid_a = auth.resolve_token(tok_a)
        assert uid_a is not None
        auth.set_user_admin(uid_a, True)

        # 2. Linux.do 单独登录产生账号 B（添加重合与不同持仓、分组与心跳）
        st_b = c.get("/api/auth/linuxdo/start", follow_redirects=False)
        state_b = st_b.headers["location"].split("state=")[1].split("&")[0]
        cb_b = c.get(f"/api/auth/linuxdo/callback?code=c1&state={state_b}", follow_redirects=False)
        ticket_b = cb_b.headers["location"].split("ticket=")[1].split("&")[0]
        ex_b = c.post("/api/auth/oauth/exchange", json={"ticket": ticket_b})
        tok_b = ex_b.json()["token"]
        uid_b = auth.resolve_token(tok_b)
        assert uid_b is not None and uid_b != uid_a

        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
                (uid_a, "600519", "贵州茅台", 1500.0, 100),
            )
            conn.execute(
                "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
                (uid_b, "600519", "贵州茅台", 1600.0, 100),
            )
            conn.execute(
                "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
                (uid_b, "000001", "平安银行", 10.5, 500),
            )
        gid_b = groups.create_group(uid_b, "科技观察")
        groups.add_stock(uid_b, gid_b, "300750", "宁德时代")
        c.post("/api/auth/heartbeat", headers={"Authorization": f"Bearer {tok_b}"}, json={"path": "/portfolio", "seconds": 45})

        # 3. 账号 A 发起绑定同一个 Linux.do，自动将 B 合并进 A
        st_bind = c.get(f"/api/auth/linuxdo/start?mode=bind&token={tok_a}", follow_redirects=False)
        state_bind = st_bind.headers["location"].split("state=")[1].split("&")[0]
        cb_bind = c.get(f"/api/auth/linuxdo/callback?code=c2&state={state_bind}", follow_redirects=False)
        cb_loc = cb_bind.headers["location"]
        assert "bound=linuxdo" in cb_loc
        assert "merged=1" in cb_loc

        me_a = c.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_a}"}).json()
        assert me_a["id"] == uid_a
        assert me_a["has_phone"] is True
        assert me_a["has_linuxdo"] is True
        assert me_a["linuxdo_username"] == "linus"
        assert me_a["is_admin"] is True

        with db.get_conn() as conn:
            assert conn.execute("SELECT 1 FROM users WHERE id=?", (uid_b,)).fetchone() is None
            h_600519 = conn.execute(
                "SELECT shares, cost FROM holdings WHERE user_id=? AND code='600519'",
                (uid_a,),
            ).fetchone()
            assert h_600519["shares"] == 200
            assert abs(h_600519["cost"] - 1550.0) < 1e-6
            assert conn.execute("SELECT COUNT(*) FROM holdings WHERE user_id=?", (uid_a,)).fetchone()[0] == 2

        overview_users = [
            u for u in admin_service.list_users_overview() if u["username"] != "admin"
        ]
        assert len(overview_users) == 1
        assert overview_users[0]["id"] == uid_a
        assert overview_users[0]["has_phone"] is True
        assert overview_users[0]["has_linuxdo"] is True
        assert overview_users[0]["linuxdo_username"] == "linus"

        # 4. 之后用 Linux.do 再次登录仍进入同一个账号 A
        st_again = c.get("/api/auth/linuxdo/start", follow_redirects=False)
        state_again = st_again.headers["location"].split("state=")[1].split("&")[0]
        cb_again = c.get(f"/api/auth/linuxdo/callback?code=c3&state={state_again}", follow_redirects=False)
        t_again = cb_again.headers["location"].split("ticket=")[1].split("&")[0]
        ex_again = c.post("/api/auth/oauth/exchange", json={"ticket": t_again})
        assert auth.resolve_token(ex_again.json()["token"]) == uid_a


def test_bind_phone_merges_admin_account_into_linuxdo_user(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ALLOW", "1")
    monkeypatch.setenv("LINUXDO_CLIENT_ID", "cid")
    monkeypatch.setenv("LINUXDO_CLIENT_SECRET", "csec")

    async def fake_fetch(code: str):
        return {"id": 8899, "username": "ld_boss", "name": "Boss", "active": True, "silenced": False}

    monkeypatch.setattr(linuxdo_oauth, "fetch_linuxdo_user", fake_fetch)

    with TestClient(main.app) as c:
        s1 = c.post("/api/auth/sms/send", json={"phone": "13900138678"})
        l1 = c.post("/api/auth/sms/login", json={"phone": "13900138678", "code": s1.json()["dev_code"]})
        uid_phone = auth.resolve_token(l1.json()["token"])
        assert uid_phone is not None
        auth.set_user_admin(uid_phone, True)
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
                (uid_phone, "600036", "招商银行", 35.0, 200),
            )

        st = c.get("/api/auth/linuxdo/start", follow_redirects=False)
        state = st.headers["location"].split("state=")[1].split("&")[0]
        cb = c.get(f"/api/auth/linuxdo/callback?code=c1&state={state}", follow_redirects=False)
        ticket = cb.headers["location"].split("ticket=")[1].split("&")[0]
        tok_ld = c.post("/api/auth/oauth/exchange", json={"ticket": ticket}).json()["token"]
        uid_ld = auth.resolve_token(tok_ld)

        b_send = c.post("/api/auth/sms/send", json={"phone": "13900138678", "purpose": "bind"})
        b_res = c.post(
            "/api/auth/bind/phone",
            headers={"Authorization": f"Bearer {tok_ld}"},
            json={"phone": "13900138678", "code": b_send.json()["dev_code"]},
        )
        assert b_res.status_code == 200
        body = b_res.json()
        assert body["merged"] is True
        assert body["profile"]["is_admin"] is True
        assert body["profile"]["has_phone"] is True
        assert body["profile"]["has_linuxdo"] is True

        assert (
            len([u for u in admin_service.list_users_overview() if u["username"] != "admin"])
            == 1
        )
        with db.get_conn() as conn:
            assert conn.execute("SELECT COUNT(*) FROM holdings WHERE user_id=?", (uid_ld,)).fetchone()[0] == 1


def test_bind_email_merges_existing_email_account(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ALLOW", "1")
    with TestClient(main.app) as c:
        e_send = c.post("/api/auth/email/send", json={"email": "boss@163.com"})
        e_login = c.post("/api/auth/email/login", json={"email": "boss@163.com", "code": e_send.json()["dev_code"]})
        uid_email = auth.resolve_token(e_login.json()["token"])

        p_send = c.post("/api/auth/sms/send", json={"phone": "13600136000"})
        p_login = c.post("/api/auth/sms/login", json={"phone": "13600136000", "code": p_send.json()["dev_code"]})
        tok_phone = p_login.json()["token"]
        uid_phone = auth.resolve_token(tok_phone)

        bind_send = c.post("/api/auth/email/send", json={"email": "boss@163.com", "purpose": "bind"})
        bind_res = c.post(
            "/api/auth/bind/email",
            headers={"Authorization": f"Bearer {tok_phone}"},
            json={"email": "boss@163.com", "code": bind_send.json()["dev_code"]},
        )
        assert bind_res.status_code == 200
        assert bind_res.json()["merged"] is True
        assert bind_res.json()["profile"]["has_email"] is True
        assert bind_res.json()["profile"]["has_phone"] is True
        assert auth.get_username(uid_email) is None
        assert auth.get_username(uid_phone) is not None


def test_bind_merge_rejects_conflicting_credentials(monkeypatch):
    monkeypatch.setenv("OTP_DEV_ALLOW", "1")
    with TestClient(main.app) as c:
        s1 = c.post("/api/auth/sms/send", json={"phone": "13500135001"})
        tok1 = c.post("/api/auth/sms/login", json={"phone": "13500135001", "code": s1.json()["dev_code"]}).json()["token"]

        s2 = c.post("/api/auth/sms/send", json={"phone": "13500135002"})
        tok2 = c.post("/api/auth/sms/login", json={"phone": "13500135002", "code": s2.json()["dev_code"]}).json()["token"]
        uid2 = auth.resolve_token(tok2)

        # tok2 再绑定到新邮箱，tok1 尝试绑定该邮箱（但 tok1 和 tok2 已有不同手机号，禁止覆盖/合并）
        e_send = c.post("/api/auth/email/send", json={"email": "conflict@163.com", "purpose": "bind"})
        c.post(
            "/api/auth/bind/email",
            headers={"Authorization": f"Bearer {tok2}"},
            json={"email": "conflict@163.com", "code": e_send.json()["dev_code"]},
        )
        e_send2 = c.post("/api/auth/email/send", json={"email": "conflict@163.com", "purpose": "bind"})
        r_conflict = c.post(
            "/api/auth/bind/email",
            headers={"Authorization": f"Bearer {tok1}"},
            json={"email": "conflict@163.com", "code": e_send2.json()["dev_code"]},
        )
        assert r_conflict.status_code == 400
        assert auth.get_username(uid2) is not None
