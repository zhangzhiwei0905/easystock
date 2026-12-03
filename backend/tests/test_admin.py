"""管理员端路由与服务的离线单元测试。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
from services import admin, auth as auth_service, deepseek, fund, groups, llm_config, portfolio

_SHANGHAI = timezone(timedelta(hours=8))


class _DummyResp:
    def __init__(self, status_code: int = 200, payload: dict | None = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def setup_admin_env(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-pass")
    admin.clear_login_attempts()
    llm_config.clear_cache()
    auth_service.init_all("")
    admin.init_db()
    llm_config.init_db()
    fund.init_db()
    groups.init_db()
    yield
    admin.clear_login_attempts()
    llm_config.clear_cache()


def _admin_headers(client: TestClient, password: str = "test-admin-pass") -> dict[str, str]:
    r = client.post("/api/admin/login", json={"password": password})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_admin_auth_rate_limit_password_change_and_registration_switch():
    client = TestClient(main.app)

    # 未登录访问管理接口返回 401
    assert client.get("/api/admin/overview").status_code == 401

    # 连续 5 次错误密码触发 429 锁定
    for _ in range(5):
        r_bad = client.post("/api/admin/login", json={"password": "wrong"})
        assert r_bad.status_code == 401
    assert client.post("/api/admin/login", json={"password": "test-admin-pass"}).status_code == 429

    # 清空计数后用初始密码登录
    admin.clear_login_attempts()
    headers = _admin_headers(client)
    assert client.get("/api/admin/me", headers=headers).json()["password_source"] == "env"

    # 在线修改密码后，旧密码失效、新密码生效
    r_pw = client.post(
        "/api/admin/security/password",
        json={"old_password": "test-admin-pass", "new_password": "new-secure-pw"},
        headers=headers,
    )
    assert r_pw.status_code == 200
    assert client.get("/api/admin/me", headers=headers).json()["password_source"] == "db"
    assert client.post("/api/admin/login", json={"password": "test-admin-pass"}).status_code == 401
    assert client.post("/api/admin/login", json={"password": "new-secure-pw"}).status_code == 200

    # 关闭注册开关后新用户注册返回 403，恢复后正常注册
    assert client.put(
        "/api/admin/security/registration",
        json={"enabled": False},
        headers=headers,
    ).status_code == 200
    r_reg_blocked = client.post(
        "/api/auth/register",
        json={"username": "newuser1", "password": "password123"},
    )
    assert r_reg_blocked.status_code == 403

    assert client.put(
        "/api/admin/security/registration",
        json={"enabled": True},
        headers=headers,
    ).status_code == 200
    r_reg_ok = client.post(
        "/api/auth/register",
        json={"username": "newuser1", "password": "password123"},
    )
    assert r_reg_ok.status_code == 200


def test_llm_config_models_and_test_connection(monkeypatch):
    client = TestClient(main.app)
    headers = _admin_headers(client)

    # 保存带 API Key 的配置，读取时脱敏返回
    r_save = client.put(
        "/api/admin/llm/config",
        json={
            "provider_name": "硅基流动",
            "base_url": "https://api.siliconflow.cn/v1/",
            "api_key": "sk-1234567890abcdef",
            "model": "deepseek-ai/DeepSeek-V3",
            "timeout_seconds": 90,
            "default_temperature": 0.3,
        },
        headers=headers,
    )
    assert r_save.status_code == 200
    cfg = r_save.json()["config"]
    assert cfg["base_url"] == "https://api.siliconflow.cn/v1"
    assert cfg["api_key_masked"] == "sk-1****cdef"
    assert cfg["api_key_source"] == "db"

    # api_key 留空保存时保留原有 key
    r_save2 = client.put(
        "/api/admin/llm/config",
        json={
            "provider_name": "硅基流动",
            "base_url": "https://api.siliconflow.cn/v1",
            "api_key": "",
            "model": "Qwen/Qwen2.5-72B-Instruct",
            "timeout_seconds": 90,
        },
        headers=headers,
    )
    assert r_save2.status_code == 200
    assert r_save2.json()["config"]["api_key_masked"] == "sk-1****cdef"
    assert llm_config.get_effective_config()["api_key"] == "sk-1234567890abcdef"

    # 模拟探测模型列表（验证 /models -> /v1/models 回退）
    model_urls: list[str] = []

    def fake_get(url, headers=None, timeout=15):
        model_urls.append(url)
        if url == "https://relay.example.com/models":
            return _DummyResp(404, text="not found")
        return _DummyResp(
            200,
            {"data": [{"id": "gpt-4o", "owned_by": "openai"}, {"id": "claude-3-5", "owned_by": "anthropic"}]},
        )

    monkeypatch.setattr(llm_config.requests, "get", fake_get)
    r_models = client.post(
        "/api/admin/llm/models",
        json={"base_url": "https://relay.example.com", "api_key": "sk-temp"},
        headers=headers,
    )
    assert r_models.status_code == 200
    body_models = r_models.json()
    assert body_models["ok"] is True
    assert [m["id"] for m in body_models["models"]] == ["claude-3-5", "gpt-4o"]
    assert model_urls == [
        "https://relay.example.com/models",
        "https://relay.example.com/v1/models",
    ]

    # 模拟测试连接
    def fake_post(url, json=None, headers=None, timeout=20):
        assert url == "https://api.siliconflow.cn/v1/chat/completions"
        assert headers["Authorization"] == "Bearer sk-1234567890abcdef"
        assert json["model"] == "Qwen/Qwen2.5-72B-Instruct"
        return _DummyResp(
            200,
            {
                "model": "Qwen/Qwen2.5-72B-Instruct",
                "choices": [{"message": {"content": "OK"}}],
                "usage": {"total_tokens": 12},
            },
        )

    monkeypatch.setattr(llm_config.requests, "post", fake_post)
    r_test = client.post("/api/admin/llm/test", json={}, headers=headers)
    assert r_test.status_code == 200
    assert r_test.json()["ok"] is True
    assert r_test.json()["reply"] == "OK"


def test_prompts_hot_override_and_reset(monkeypatch):
    client = TestClient(main.app)
    headers = _admin_headers(client)

    r_list = client.get("/api/admin/prompts", headers=headers)
    assert r_list.status_code == 200
    assert len(r_list.json()["prompts"]) == 9

    # 修改 stock_summary 提示词并验证热生效
    custom_sys = "只输出三句话点评。"
    r_upd = client.put(
        "/api/admin/prompts/stock_summary",
        json={"system_prompt": custom_sys},
        headers=headers,
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["prompt"]["is_custom"] is True

    captured_systems: list[str] = []

    def fake_chat(system, user, **kwargs):
        captured_systems.append(system)
        return "简短点评"

    monkeypatch.setattr(deepseek, "_chat", fake_chat)
    deepseek.stock_summary("贵州茅台", "600519", "现价=1700")
    assert captured_systems[-1] == custom_sys

    # 恢复默认
    r_reset = client.post("/api/admin/prompts/stock_summary/reset", headers=headers)
    assert r_reset.status_code == 200
    assert r_reset.json()["prompt"]["is_custom"] is False

    deepseek.stock_summary("贵州茅台", "600519", "现价=1700")
    assert captured_systems[-1] != custom_sys


def test_user_heartbeat_ai_logging_and_portfolio_inspection(monkeypatch):
    client = TestClient(main.app)
    admin_headers = _admin_headers(client)

    # 注册普通用户并写入股票持仓、基金、交易与自选分组
    r_reg = client.post(
        "/api/auth/register",
        json={"username": "investor1", "password": "password123"},
    )
    assert r_reg.status_code == 200
    user_token = r_reg.json()["token"]
    user_headers = {"Authorization": f"Bearer {user_token}"}
    uid = auth_service.resolve_token(user_token)
    assert uid is not None

    portfolio.record_trade(uid, "600519", "贵州茅台", "buy", 1600.0, 100, "2026-12-03", note="建仓")
    fund.add_fund_holding(uid, "110011", "易方达中小盘", 10000.0)
    gid = groups.create_group(uid, "核心观察")
    groups.add_stock(uid, gid, "300750", "宁德时代")

    # 模拟心跳：20s 内重复心跳不重复累加，后续心跳正常累加
    t1 = datetime(2026, 12, 3, 10, 0, 0, tzinfo=_SHANGHAI)
    t2 = datetime(2026, 12, 3, 10, 0, 10, tzinfo=_SHANGHAI)
    t3 = datetime(2026, 12, 3, 10, 1, 10, tzinfo=_SHANGHAI)
    assert admin.record_user_heartbeat(uid, path="/stock", seconds=60, now=t1)["counted"] is True
    assert admin.record_user_heartbeat(uid, path="/news", seconds=60, now=t2)["counted"] is False
    res3 = admin.record_user_heartbeat(uid, path="/portfolio", seconds=60, now=t3)
    assert res3["counted"] is True
    assert res3["active_seconds"] == 120

    # 带普通用户 token 触发一次 AI 请求（模拟上游 LLM 返回）
    client.put(
        "/api/admin/llm/config",
        json={
            "provider_name": "DeepSeek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-user-log-test",
            "model": "deepseek-chat",
        },
        headers=admin_headers,
    )
    monkeypatch.setattr(
        deepseek.requests,
        "post",
        lambda url, json=None, headers=None, timeout=120: _DummyResp(
            200,
            {
                "model": "deepseek-chat",
                "choices": [{"message": {"content": "## 核心主线\n算力景气延续"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 35, "total_tokens": 155},
            },
        ),
    )
    monkeypatch.setattr(
        "services.news._FETCHERS",
        {
            "cls": lambda limit=50: (
                [{
                    "id": "cls:1",
                    "source": "cls",
                    "source_label": "财联社",
                    "also_sources": [],
                    "title": "光通信需求持续增长",
                    "summary": "800G 订单饱满",
                    "published_at": "2026-12-03 10:00:00",
                    "timestamp": int(t1.timestamp()),
                    "importance": "high",
                    "category": "a_stock",
                    "tags": ["光通信"],
                    "stocks": [{"code": "300308", "name": "中际旭创"}],
                    "url": "",
                }],
                True,
                None,
            ),
            "eastmoney": lambda limit=50: ([], False, "skip"),
            "wallstreetcn": lambda limit=50: ([], False, "skip"),
        },
    )
    monkeypatch.setattr("services.astock.tencent_quote", lambda codes: {
        "600519": {"name": "贵州茅台", "price": 1700.0, "last_close": 1680.0, "change_pct": 1.19},
    })
    monkeypatch.setattr(fund, "fund_valuations", lambda codes: {
        "110011": {"name": "易方达中小盘", "gszzl": 1.5, "gztime": "2026-12-03 10:00"},
    })

    r_digest = client.post("/api/news/ai-digest", json={"scope": "all"}, headers=user_headers)
    assert r_digest.status_code == 200
    assert r_digest.json()["ok"] is True

    # 校验管理员总览、用户列表、用户详情（持仓 + AI 请求内容）与全站 AI 日志
    r_ov = client.get("/api/admin/overview", headers=admin_headers)
    assert r_ov.status_code == 200
    assert r_ov.json()["total_users"] == 1
    assert r_ov.json()["ai_calls_total"] == 1
    assert r_ov.json()["ai_tokens_total"] == 155

    r_users = client.get("/api/admin/users", headers=admin_headers)
    assert r_users.status_code == 200
    u_row = r_users.json()["users"][0]
    assert u_row["username"] == "investor1"
    assert u_row["holdings_count"] == 1
    assert u_row["fund_count"] == 1
    assert u_row["trade_count"] == 1
    assert u_row["watchlist_count"] == 1
    assert u_row["ai_calls_total"] == 1
    assert u_row["ai_tokens_total"] == 155
    assert u_row["total_seconds"] >= 120

    r_detail = client.get(f"/api/admin/users/{uid}/detail", headers=admin_headers)
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert detail["stock_holdings"]["rows"][0]["code"] == "600519"
    assert detail["stock_holdings"]["rows"][0]["shares"] == 100.0
    assert detail["stock_holdings"]["rows"][0]["market_value"] == 170000.0
    assert detail["stock_holdings"]["rows"][0]["pnl"] > 9900.0
    assert detail["fund_holdings"][0]["code"] == "110011"
    assert detail["fund_holdings"][0]["today_pnl"] == 150.0
    assert len(detail["trades"]) == 1
    assert detail["groups"][0]["name"] == "核心观察"
    assert len(detail["ai_logs"]) == 1
    assert "光通信需求持续增长" in detail["ai_logs"][0]["request_content"]
    assert detail["ai_logs"][0]["total_tokens"] == 155

    r_logs = client.get("/api/admin/llm/logs", headers=admin_headers)
    assert r_logs.status_code == 200
    assert r_logs.json()["total"] == 1
    assert r_logs.json()["items"][0]["username"] == "investor1"
