"""AI 金融助手路由 — ElevenLabs Agent 对话代理（右下角聊天气泡用）。

/status                供前端探测是否显示气泡（不消耗额度）
/conversations         建会话（拿到 conversation_id，多轮上下文在 ElevenLabs 侧）
/conversations/{id}/messages  发消息并同步返回 agent 回答
均免登录，每 IP 限频防刷；浏览器全程不直连 ElevenLabs。
"""
from __future__ import annotations

import re
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from services import elevenlabs, llm_config

router = APIRouter(prefix="/api/agent", tags=["agent"])

_CONV_ID_RE = re.compile(r"^conv_[A-Za-z0-9]+$")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/status")
def status():
    """enabled 控制气泡显隐；greeting 为控制台配置的开场白（5 分钟缓存），
    供前端每次打开面板时刷新；未配置或上游失败时为 null，前端回退本地默认。"""
    if not elevenlabs.configured():
        return {"enabled": False, "greeting": None}
    try:
        greeting = elevenlabs.get_greeting()
    except elevenlabs.ElevenLabsError:
        greeting = ""
    return {"enabled": True, "greeting": greeting or None}


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class TTSBody(BaseModel):
    text: str = Field(min_length=1, max_length=1500)


@router.post("/conversations")
def create_conversation(request: Request, response: Response):
    response.headers.update({"Cache-Control": "no-store"})
    if elevenlabs.rate_limited("conversation", _client_ip(request)):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
    try:
        return {"conversation_id": elevenlabs.create_conversation()}
    except elevenlabs.ElevenLabsNotConfigured:
        raise HTTPException(status_code=503, detail="AI 助手尚未配置") from None
    except elevenlabs.ElevenLabsError:
        raise HTTPException(status_code=502, detail="AI 助手服务暂时不可用") from None


@router.post("/conversations/{conversation_id}/messages")
def send_message(conversation_id: str, body: MessageBody, request: Request, response: Response):
    response.headers.update({"Cache-Control": "no-store"})
    if not _CONV_ID_RE.match(conversation_id):
        raise HTTPException(status_code=400, detail="会话 ID 格式不正确")
    if elevenlabs.rate_limited("message", _client_ip(request)):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
    started = time.perf_counter()
    try:
        reply = elevenlabs.send_message(conversation_id, body.text)
        llm_config.record_usage_log(
            scene="agent_chat",
            model="elevenlabs-agent",
            request_summary=f"AI 金融助手对话：{body.text[:60]}",
            request_content=body.text,
            response_preview=reply,
            latency_ms=int((time.perf_counter() - started) * 1000),
            ok=True,
        )
        return {"reply": reply}
    except elevenlabs.ElevenLabsNotConfigured:
        raise HTTPException(status_code=503, detail="AI 助手尚未配置") from None
    except elevenlabs.ElevenLabsError as exc:
        llm_config.record_usage_log(
            scene="agent_chat",
            model="elevenlabs-agent",
            request_summary=f"AI 金融助手对话：{body.text[:60]}",
            request_content=body.text,
            latency_ms=int((time.perf_counter() - started) * 1000),
            ok=False,
            error=str(exc),
        )
        raise HTTPException(status_code=502, detail="AI 助手暂时没能回答，请稍后重试") from None


@router.post("/tts")
def tts(body: TTSBody, request: Request):
    """把 agent 回答文本合成为 mp3（音色动态取 Agent 控制台配置）。

    前端失败时回退系统 TTS，所以这里错误统一 502 即可。
    """
    if elevenlabs.rate_limited("tts", _client_ip(request)):
        raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
    try:
        audio = elevenlabs.synthesize_speech(body.text)
    except elevenlabs.ElevenLabsNotConfigured:
        raise HTTPException(status_code=503, detail="AI 助手尚未配置") from None
    except elevenlabs.ElevenLabsError:
        raise HTTPException(status_code=502, detail="语音合成暂时不可用") from None
    return Response(content=audio, media_type="audio/mpeg",
                    headers={"Cache-Control": "no-store"})
