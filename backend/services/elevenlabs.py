"""ElevenLabs Conversational AI 客户端 — 右下角 AI 金融助手的对话代理。

走 ElevenLabs Chat API（服务端 REST）：
  POST /v1/convai/conversations                      → 建会话，拿 conversation_id
  POST /v1/convai/conversations/{id}/messages        → 发用户消息，同步拿 agent 回答
浏览器全程只访问本站，不与 ElevenLabs 建立任何连接（境内浏览器直连
wss://api.elevenlabs.io 会被中断，websocket 中继方案已弃用，详见
docs/elevenlabs-agent-prompt.md）。多轮上下文由 ElevenLabs 按
conversation_id 服务端保持。API key 永不出后端，仅用 requests。
"""
from __future__ import annotations

import collections
import hashlib
import threading
import time
from collections import defaultdict, deque

import requests

from config import (
    ELEVENLABS_AGENT_ID,
    ELEVENLABS_API_BASE,
    ELEVENLABS_API_KEY,
    ELEVENLABS_TTS_MODEL,
)


class ElevenLabsError(Exception):
    """上游请求失败（网络 / HTTP 非 200 / 返回体异常）。"""


class ElevenLabsNotConfigured(Exception):
    """未配置 ELEVENLABS_API_KEY 或 ELEVENLABS_AGENT_ID。"""


def configured() -> bool:
    return bool(ELEVENLABS_API_KEY and ELEVENLABS_AGENT_ID)


def _headers() -> dict:
    return {"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"}


def _request(method: str, path: str, json_body: dict | None, timeout: float) -> dict:
    if not configured():
        raise ElevenLabsNotConfigured("未配置 ELEVENLABS_API_KEY / ELEVENLABS_AGENT_ID")
    url = ELEVENLABS_API_BASE.rstrip("/") + path
    try:
        r = requests.request(method, url, headers=_headers(), json=json_body, timeout=timeout)
    except requests.RequestException as e:
        raise ElevenLabsError(f"ElevenLabs 请求失败: {e}") from e
    if r.status_code != 200:
        raise ElevenLabsError(f"ElevenLabs HTTP {r.status_code}: {r.text[:200]}")
    try:
        return r.json()
    except ValueError as e:
        raise ElevenLabsError("ElevenLabs 返回非 JSON") from e


def create_conversation() -> str:
    """创建一个新会话，返回 conversation_id（多轮上下文由 ElevenLabs 保持）。"""
    data = _request(
        "POST",
        "/v1/convai/conversations",
        {"agent": {"type": "persisted", "agent_id": ELEVENLABS_AGENT_ID}},
        timeout=15,
    )
    conv_id = data.get("conversation_id")
    if not isinstance(conv_id, str) or not conv_id.strip():
        raise ElevenLabsError("ElevenLabs 响应中没有 conversation_id")
    return conv_id


def send_message(conversation_id: str, text: str) -> str:
    """在既有会话里发一条用户消息，同步返回 agent 的回答文本。

    LLM 生成同步等待，超时放宽到 110s（与 DeepSeek 接口同量级）。
    """
    data = _request(
        "POST",
        f"/v1/convai/conversations/{conversation_id}/messages",
        {"input": [{"type": "user_message",
                    "content": [{"type": "text", "text": text}]}]},
        timeout=110,
    )
    if data.get("status") == "failed":
        err = data.get("error") or {}
        raise ElevenLabsError(f"agent 回答失败: {str(err)[:200]}")
    parts = [
        item.get("text", "")
        for item in data.get("output", [])
        if isinstance(item, dict) and item.get("type") == "text" and item.get("role") == "agent"
    ]
    reply = "\n".join(p for p in parts if p).strip()
    if not reply:
        raise ElevenLabsError("agent 没有返回回答")
    return reply


# ── Agent 控制台配置（开场白 + 播报音色；Chat API 建会话不返回这些） ──────────
_AGENT_INFO_TTL = 300  # 秒：控制台改配置并发布后，站内最迟 5 分钟生效
_agent_info_cache: dict[str, str] | None = None  # None=未缓存（monotonic 起点不定，不能拿时间戳当哨兵）
_agent_info_cached_at: float = 0.0
_agent_info_lock = threading.Lock()


def _agent_info() -> dict[str, str]:
    """读 Agent 详情（first_message / tts.voice_id），带 TTL 缓存。"""
    global _agent_info_cache, _agent_info_cached_at
    with _agent_info_lock:
        if (_agent_info_cache is not None
                and time.monotonic() - _agent_info_cached_at < _AGENT_INFO_TTL):
            return _agent_info_cache
    data = _request("GET", f"/v1/convai/agents/{ELEVENLABS_AGENT_ID}", None, 15)
    agent_cfg = data.get("conversation_config", {}).get("agent", {})
    first_message = agent_cfg.get("first_message")
    voice_id = data.get("conversation_config", {}).get("tts", {}).get("voice_id")
    info = {
        "first_message": first_message.strip() if isinstance(first_message, str) else "",
        "voice_id": voice_id.strip() if isinstance(voice_id, str) else "",
    }
    with _agent_info_lock:
        _agent_info_cache = info
        _agent_info_cached_at = time.monotonic()
    return info


def get_greeting() -> str:
    """Agent 控制台配置的开场白；未配置或为空返回空串。"""
    return _agent_info()["first_message"]


def get_voice_id() -> str:
    """Agent 控制台配置的播报音色 ID；读不到返回空串（调用方决定回退）。"""
    return _agent_info()["voice_id"]


# ── 语音播报（TTS 合成，mp3） ────────────────────────────────────────────
_TTS_AUDIO_CACHE_LIMIT = 16  # 条（约几 MB 上限；同文本重播/静音重开不重复计费）
_tts_cache: collections.OrderedDict[str, bytes] = collections.OrderedDict()


def synthesize_speech(text: str) -> bytes:
    """用 Agent 音色合成 mp3 音频。同 (模型, 音色, 文本) 命中内存缓存。"""
    voice_id = get_voice_id()
    if not voice_id:
        raise ElevenLabsError("Agent 未配置音色")
    cache_key = hashlib.md5(f"{ELEVENLABS_TTS_MODEL}|{voice_id}|{text}".encode()).hexdigest()
    with _agent_info_lock:  # 复用一把锁足够（低频操作）
        cached = _tts_cache.get(cache_key)
        if cached is not None:
            _tts_cache.move_to_end(cache_key)
            return cached
    url = (ELEVENLABS_API_BASE.rstrip("/")
           + f"/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128")
    try:
        r = requests.post(
            url,
            headers=_headers(),
            json={"text": text, "model_id": ELEVENLABS_TTS_MODEL},
            timeout=30,
        )
    except requests.RequestException as e:
        raise ElevenLabsError(f"ElevenLabs TTS 请求失败: {e}") from e
    if r.status_code != 200:
        raise ElevenLabsError(f"ElevenLabs TTS HTTP {r.status_code}: {r.text[:200]}")
    audio = r.content
    if not audio:
        raise ElevenLabsError("ElevenLabs TTS 返回空音频")
    with _agent_info_lock:
        _tts_cache[cache_key] = audio
        while len(_tts_cache) > _TTS_AUDIO_CACHE_LIMIT:
            _tts_cache.popitem(last=False)
    return audio


# ── 每 IP 滑动窗口限频（每轮对话都消耗 ElevenLabs LLM/TTS 额度） ───────────
_RATE_LIMITS = {
    "conversation": (10, 60),   # 建会话：10 次/分钟
    "message": (30, 60),        # 发消息：30 次/分钟
    "tts": (30, 60),            # 语音合成：30 次/分钟（与消息同频）
}
_hits: dict[str, deque[float]] = defaultdict(deque)
_hits_lock = threading.Lock()


def rate_limited(kind: str, key: str) -> bool:
    """记录一次访问并判断该 key 是否已超限。kind 见 _RATE_LIMITS。"""
    limit, window_secs = _RATE_LIMITS.get(kind, _RATE_LIMITS["message"])
    now = time.monotonic()
    full_key = f"{kind}:{key}"
    with _hits_lock:
        window = _hits[full_key]
        while window and now - window[0] > window_secs:
            window.popleft()
        if len(window) >= limit:
            return True
        window.append(now)
        return False
