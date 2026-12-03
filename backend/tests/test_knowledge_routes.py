from fastapi.testclient import TestClient

SNAPSHOT_FIELDS = {"ok", "slug", "as_of", "industry", "companies", "warnings"}


def _client():
    import main
    return TestClient(main.app)


def _admin_headers():
    from services import admin as admin_service
    return {"X-Admin-Token": admin_service.create_admin_session()}


def _topic():
    return {
        "slug": "test",
        "title": "测试行业",
        "tags": ["测试"],
        "board": {"name": "测试行业", "code": "BK0001"},
        "lead": "测试导语",
        "sections": [
            {"id": "sec-1", "title": "行业概览", "body": "这是测试行业概览正文。"},
            {"id": "sec-2", "title": "产业链逻辑", "body": "这是产业链正文。"},
        ],
        "chain": [
            {
                "id": "upstream",
                "stage": "上游",
                "title": "上游环节",
                "nodes": [
                    {
                        "id": "node-1",
                        "name": "核心设备",
                        "summary": "提供核心设备",
                        "key_logic": "高壁垒",
                        "leaders": [{"code": "000001", "name": "平安银行", "highlight": "测试龙头"}],
                        "global_leaders": ["Global Corp"],
                    }
                ],
            }
        ],
        "companies": [
            {
                "code": "000001",
                "name": "平安银行",
                "highlight": "测试龙头",
                "stage_names": ["上游"],
                "node_names": ["核心设备"],
                "node_ids": ["node-1"],
            }
        ],
        "glossary": [{"term": "设备", "plain": "生产工具"}],
    }


def test_snapshot_fetches_board_by_code_and_quotes_leaders(monkeypatch):
    from cache import clear_cache
    from routers import knowledge as kr

    clear_cache()
    monkeypatch.setattr(kr.knowledge, "load_topic", lambda slug: _topic())
    board_calls = []
    monkeypatch.setattr(
        kr.astock,
        "eastmoney_board_quotes",
        lambda codes: board_calls.append(list(codes)) or {
            "BK0001": {
                "name": "测试行业",
                "code": "BK0001",
                "change_pct": 1.25,
                "change_5d_pct": 3.4,
                "up_count": 20,
                "down_count": 5,
                "leader": "平安银行",
            }
        },
    )
    monkeypatch.setattr(
        kr.astock,
        "tencent_quote",
        lambda codes: {
            "000001": {
                "name": "平安银行",
                "price": 10.5,
                "change_pct": 1.2,
                "pe_ttm": 5.5,
                "mcap_yi": 2000.0,
                "amount_wan": 54321.0,
                "quote_time": "20261127103000",
            }
        },
    )

    with _client() as client:
        assert client.get("/api/knowledge/test/snapshot").status_code == 401
        resp = client.get("/api/knowledge/test/snapshot", headers=_admin_headers())
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == SNAPSHOT_FIELDS
    assert board_calls == [["BK0001"]]
    assert data["industry"]["code"] == "BK0001"
    assert data["industry"]["change_pct"] == 1.25
    assert data["companies"][0]["code"] == "000001"
    assert data["companies"][0]["amount_wan"] == 54321.0
    assert data["warnings"] == []


def test_snapshot_falls_back_to_board_name_when_code_missing(monkeypatch):
    from cache import clear_cache
    from routers import knowledge as kr

    clear_cache()
    topic = _topic()
    topic["board"] = {"name": "测试行业"}
    monkeypatch.setattr(kr.knowledge, "load_topic", lambda slug: topic)
    monkeypatch.setattr(
        kr.astock,
        "industry_comparison",
        lambda top_n: {
            "top": [{"name": "测试行业", "code": "BK9999", "change_pct": -0.5, "up_count": 3, "down_count": 7, "leader": "测试股"}],
            "bottom": [],
            "total": 1,
        },
    )
    monkeypatch.setattr(kr.astock, "tencent_quote", lambda codes: {})

    with _client() as client:
        data = client.get("/api/knowledge/test/snapshot", headers=_admin_headers()).json()
    assert data["industry"]["code"] == "BK9999"
    assert "部分龙头公司行情暂不可用" in data["warnings"]


def test_snapshot_degrades_gracefully_on_upstream_errors(monkeypatch):
    from cache import clear_cache
    from routers import knowledge as kr

    clear_cache()
    monkeypatch.setattr(kr.knowledge, "load_topic", lambda slug: _topic())
    monkeypatch.setattr(kr.astock, "eastmoney_board_quotes", lambda codes: {})

    def boom(*_args, **_kwargs):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(kr.astock, "industry_comparison", boom)
    monkeypatch.setattr(kr.astock, "tencent_quote", boom)

    with _client() as client:
        resp = client.get("/api/knowledge/test/snapshot", headers=_admin_headers())
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["industry"] is None
    assert data["companies"] == []
    assert len(data["warnings"]) == 2


def test_snapshot_returns_404_for_unknown_topic():
    with _client() as client:
        resp = client.get("/api/knowledge/no-such-industry/snapshot", headers=_admin_headers())
    assert resp.status_code == 404


def test_ask_returns_grounded_answer_and_filters_unknown_sections(monkeypatch):
    from cache import clear_cache
    from routers import knowledge as kr

    clear_cache()
    monkeypatch.setattr(kr.knowledge, "load_topic", lambda slug: _topic())
    monkeypatch.setattr(
        kr,
        "knowledge_grounded_answer",
        lambda title, question, context: {
            "answer": "上游核心设备具备较高技术壁垒。",
            "grounding": "knowledge",
            "section_ids": ["sec-1", "bad-id"],
        },
    )

    with _client() as client:
        assert client.post("/api/knowledge/test/ask", json={"question": "上游壁垒是什么？"}).status_code == 401
        resp = client.post(
            "/api/knowledge/test/ask",
            json={"question": "上游壁垒是什么？"},
            headers=_admin_headers(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["grounding"] == "knowledge"
    assert data["section_ids"] == ["sec-1"]


def test_ask_handles_deepseek_failure_and_short_question(monkeypatch):
    from cache import clear_cache
    from routers import knowledge as kr
    from services.deepseek import DeepSeekError

    clear_cache()
    monkeypatch.setattr(kr.knowledge, "load_topic", lambda slug: _topic())

    def fail(*_args, **_kwargs):
        raise DeepSeekError("API 限流")

    monkeypatch.setattr(kr, "knowledge_grounded_answer", fail)

    with _client() as client:
        ah = _admin_headers()
        short_resp = client.post("/api/knowledge/test/ask", json={"question": "a"}, headers=ah)
        err_resp = client.post("/api/knowledge/test/ask", json={"question": "设备怎么赚钱？"}, headers=ah)
        removed_resp = client.post("/api/knowledge/panorama/preview", json={"industry": "半导体"}, headers=ah)

    assert short_resp.status_code == 422
    assert err_resp.status_code == 200
    assert err_resp.json()["ok"] is False
    assert "API 限流" in err_resp.json()["error"]
    assert removed_resp.status_code == 404
