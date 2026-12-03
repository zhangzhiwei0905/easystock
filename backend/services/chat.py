"""盘中实时聊天室与弹幕中心 — 纯内存连接管理、近期环形队列与速率限制（不落历史库、不设私聊）。"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import WebSocket

_SHANGHAI_TZ = timezone(timedelta(hours=8))
_HISTORY_LIMIT = 30
_SEND_COOLDOWN_SEC = 2.0
_HTTP_PRESENCE_TTL_SEC = 18.0
_STOCK_CODE_RE = re.compile(r"(?:\$|#)?((?:60|00|30|68|8[0-9]|51|56|58|15|16)\d{4})\b")


def _now_shanghai_hhmm() -> str:
    return datetime.now(tz=_SHANGHAI_TZ).strftime("%H:%M")


def extract_stock_codes(text: str) -> list[str]:
    seen: list[str] = []
    for code in _STOCK_CODE_RE.findall(text or ""):
        if code not in seen:
            seen.append(code)
            if len(seen) >= 3:
                break
    return seen


class ChatHub:
    """线程/协程安全的纯内存聊天与弹幕广播中心。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._messages: deque[dict[str, Any]] = deque(maxlen=_HISTORY_LIMIT)
        self._next_id = 1
        self._ws_clients: dict[WebSocket, dict[str, Any]] = {}
        self._http_presence: dict[int, float] = {}
        self._last_send: dict[int, float] = {}

    def reset(self) -> None:
        with self._lock:
            self._messages.clear()
            self._next_id = 1
            self._ws_clients.clear()
            self._http_presence.clear()
            self._last_send.clear()

    def register_ws(self, ws: WebSocket, user_id: int, author: str, avatar_url: str = "") -> None:
        with self._lock:
            self._ws_clients[ws] = {
                "user_id": int(user_id),
                "author": author,
                "avatar_url": avatar_url,
            }
            self._http_presence.pop(int(user_id), None)

    def unregister_ws(self, ws: WebSocket) -> None:
        with self._lock:
            self._ws_clients.pop(ws, None)

    def touch_http_presence(self, user_id: int) -> None:
        now = time.monotonic()
        with self._lock:
            self._http_presence[int(user_id)] = now
            cutoff = now - _HTTP_PRESENCE_TTL_SEC
            for uid in [k for k, ts in self._http_presence.items() if ts < cutoff]:
                self._http_presence.pop(uid, None)

    def online_count(self) -> int:
        now = time.monotonic()
        cutoff = now - _HTTP_PRESENCE_TTL_SEC
        with self._lock:
            active_uids = {int(meta["user_id"]) for meta in self._ws_clients.values()}
            for uid, ts in list(self._http_presence.items()):
                if ts >= cutoff:
                    active_uids.add(uid)
                else:
                    self._http_presence.pop(uid, None)
            return len(active_uids)

    def recent_messages(self, since_id: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            if since_id > 0:
                return [dict(m) for m in self._messages if int(m["id"]) > since_id]
            return [dict(m) for m in self._messages]

    def latest_id(self) -> int:
        with self._lock:
            if not self._messages:
                return 0
            return int(self._messages[-1]["id"])

    def create_message(
        self,
        user_id: int,
        author: str,
        avatar_url: str,
        raw_text: str,
        stance: str = "neutral",
        as_danmaku: bool = True,
    ) -> dict[str, Any]:
        clean_text = re.sub(r"[\r\n\t\x00-\x1f\x7f]+", " ", (raw_text or "")).strip()
        if not clean_text:
            raise ValueError("消息内容不能为空")
        max_len = 45 if as_danmaku else 120
        if len(clean_text) > max_len:
            raise ValueError(f"{'弹幕' if as_danmaku else '聊天'}消息最多 {max_len} 字")

        clean_stance = stance if stance in ("neutral", "bull", "bear") else "neutral"
        now = time.monotonic()
        with self._lock:
            prev_ts = self._last_send.get(int(user_id), 0.0)
            if now - prev_ts < _SEND_COOLDOWN_SEC:
                raise ValueError("发言太快了，请间隔 2 秒再试")
            self._last_send[int(user_id)] = now
            msg = {
                "id": self._next_id,
                "user_id": int(user_id),
                "author": (author or "").strip()[:24] or f"用户{user_id}",
                "avatar_url": avatar_url or "",
                "text": clean_text,
                "stance": clean_stance,
                "as_danmaku": bool(as_danmaku),
                "stocks": extract_stock_codes(clean_text),
                "time": _now_shanghai_hhmm(),
                "ts": int(time.time() * 1000),
            }
            self._next_id += 1
            self._messages.append(msg)
            return dict(msg)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False)
        with self._lock:
            targets = list(self._ws_clients.keys())
        if not targets:
            return
        dead: list[WebSocket] = []

        async def _send_one(ws: WebSocket) -> None:
            try:
                await ws.send_text(raw)
            except Exception:
                dead.append(ws)

        await asyncio.gather(*[_send_one(ws) for ws in targets], return_exceptions=True)
        if dead:
            with self._lock:
                for ws in dead:
                    self._ws_clients.pop(ws, None)


hub = ChatHub()
