"""盘中实时聊天室与弹幕路由 — WebSocket 实时通道 + HTTP 轮询降级兜底（严格仅登录后可用）。"""
from __future__ import annotations

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from routers.auth import _bearer, current_user
from services import auth
from services.chat import hub

router = APIRouter(tags=["chat"])


class ChatSendReq(BaseModel):
    text: str
    stance: str = "neutral"
    as_danmaku: bool = True


def _resolve_ws_user(ws: WebSocket, token_query: str) -> Optional[dict]:
    token = (token_query or "").strip() or _bearer(ws.headers.get("authorization"))
    uid = auth.resolve_token(token)
    if uid is None:
        return None
    return auth.get_user_profile(uid)


@router.websocket("/api/ws/chat")
async def chat_websocket(ws: WebSocket, token: str = Query(default="")):
    profile = _resolve_ws_user(ws, token)
    if not profile:
        await ws.accept()
        await ws.close(code=4401, reason="请先登录")
        return

    await ws.accept()
    uid = int(profile["id"])
    author = str(profile["display_name"] or profile["username"])
    avatar_url = str(profile.get("avatar_url") or "")
    hub.register_ws(ws, uid, author, avatar_url)

    try:
        await ws.send_text(
            json.dumps(
                {
                    "type": "init",
                    "self_user_id": uid,
                    "online_count": hub.online_count(),
                    "messages": hub.recent_messages(),
                },
                ensure_ascii=False,
            )
        )
        await hub.broadcast({"type": "presence", "online_count": hub.online_count()})

        while True:
            raw = await ws.receive_text()
            try:
                frame = json.loads(raw)
            except Exception:
                continue
            if not isinstance(frame, dict):
                continue
            ftype = frame.get("type")
            if ftype == "ping":
                await ws.send_text('{"type":"pong"}')
                continue
            if ftype == "send":
                latest_profile = auth.get_user_profile(uid) or profile
                cur_author = str(latest_profile.get("display_name") or latest_profile.get("username") or author)
                cur_avatar = str(latest_profile.get("avatar_url") or avatar_url)
                try:
                    msg = hub.create_message(
                        user_id=uid,
                        author=cur_author,
                        avatar_url=cur_avatar,
                        raw_text=str(frame.get("text") or ""),
                        stance=str(frame.get("stance") or "neutral"),
                        as_danmaku=bool(frame.get("as_danmaku", True)),
                    )
                except ValueError as exc:
                    await ws.send_text(
                        json.dumps({"type": "error", "detail": str(exc)}, ensure_ascii=False)
                    )
                    continue
                await hub.broadcast({"type": "msg", "message": msg})
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister_ws(ws)
        await hub.broadcast({"type": "presence", "online_count": hub.online_count()})


@router.get("/api/chat/poll")
def chat_poll(
    since_id: int = Query(default=0, ge=0),
    uid: int = Depends(current_user),
):
    """HTTP 短轮询兜底（在反向代理尚未开启 WebSocket 升级时自动启用）。"""
    hub.touch_http_presence(uid)
    return {
        "online_count": hub.online_count(),
        "self_user_id": uid,
        "messages": hub.recent_messages(since_id=since_id),
        "latest_id": hub.latest_id(),
    }


@router.post("/api/chat/send")
async def chat_send(req: ChatSendReq, uid: int = Depends(current_user)):
    """HTTP 发消息兜底（同时向所有在线 WebSocket 广播）。"""
    profile = auth.get_user_profile(uid)
    if not profile:
        raise HTTPException(status_code=401, detail="账号不存在")
    hub.touch_http_presence(uid)
    try:
        msg = hub.create_message(
            user_id=uid,
            author=str(profile["display_name"] or profile["username"]),
            avatar_url=str(profile.get("avatar_url") or ""),
            raw_text=req.text,
            stance=req.stance,
            as_danmaku=req.as_danmaku,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await hub.broadcast({"type": "msg", "message": msg})
    return {"ok": True, "message": msg, "online_count": hub.online_count()}
