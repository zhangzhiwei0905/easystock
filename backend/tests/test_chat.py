"""盘中实时聊天室与弹幕接口测试（仅登录后可用）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import main
from services import chat


def _register_and_token(client: TestClient, username: str) -> str:
    resp = client.post("/api/auth/register", json={"username": username, "password": "secret1"})
    assert resp.status_code == 200
    return resp.json()["token"]


def test_chat_requires_login():
    with TestClient(main.app) as c:
        assert c.get("/api/chat/poll").status_code == 401
        assert c.post("/api/chat/send", json={"text": "hello"}).status_code == 401
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with c.websocket_connect("/api/ws/chat") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4401


def test_ws_chat_and_danmaku_broadcast_and_rate_limit():
    with TestClient(main.app) as c:
        t1 = _register_and_token(c, "trader1")
        t2 = _register_and_token(c, "trader2")

        with c.websocket_connect(f"/api/ws/chat?token={t1}") as ws1:
            init1 = ws1.receive_json()
            assert init1["type"] == "init"
            assert init1["online_count"] >= 1
            assert ws1.receive_json()["type"] == "presence"

            with c.websocket_connect(f"/api/ws/chat?token={t2}") as ws2:
                init2 = ws2.receive_json()
                assert init2["online_count"] == 2
                # 消费掉 ws1/ws2 的 presence 帧
                p1 = ws1.receive_json()
                assert p1["type"] == "presence" and p1["online_count"] == 2
                p2 = ws2.receive_json()
                assert p2["type"] == "presence"

                # 发弹幕消息，双方都应收到且识别出 000530 股票代码
                ws1.send_json(
                    {
                        "type": "send",
                        "text": "看看 $000530 冰山冷热",
                        "stance": "bull",
                        "as_danmaku": True,
                    }
                )
                b1 = ws1.receive_json()
                b2 = ws2.receive_json()
                assert b1["type"] == "msg" and b2["type"] == "msg"
                assert b2["message"]["author"] == "trader1"
                assert b2["message"]["stance"] == "bull"
                assert b2["message"]["stocks"] == ["000530"]

                # 2 秒冷却内再次发送触发错帧
                ws1.send_json({"type": "send", "text": "再发一句", "as_danmaku": True})
                err = ws1.receive_json()
                assert err["type"] == "error" and "间隔" in err["detail"]


def test_http_poll_and_send_fallback_with_length_cap():
    with TestClient(main.app) as c:
        token = _register_and_token(c, "http_user")
        headers = {"Authorization": f"Bearer {token}"}

        bad = c.post(
            "/api/chat/send",
            headers=headers,
            json={"text": "x" * 46, "as_danmaku": True},
        )
        assert bad.status_code == 400

        ok = c.post(
            "/api/chat/send",
            headers=headers,
            json={"text": "关注 300750 承接", "stance": "neutral", "as_danmaku": True},
        )
        assert ok.status_code == 200
        msg = ok.json()["message"]
        assert msg["stocks"] == ["300750"]

        poll = c.get("/api/chat/poll?since_id=0", headers=headers)
        assert poll.status_code == 200
        assert len(poll.json()["messages"]) == 1
        assert chat.hub.latest_id() == msg["id"]
