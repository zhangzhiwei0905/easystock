"""Linux.do Connect OAuth2 登录与一次性 ticket 换取服务。"""
from __future__ import annotations

import inspect
import secrets
import threading
import time
from typing import Optional
from urllib.parse import urlencode

import httpx

import config

AUTHORIZE_URL = "https://connect.linux.do/oauth2/authorize"

_STATE_TTL = 600.0
_TICKET_TTL = 60.0

_LOCK = threading.Lock()
_STATES: dict[str, dict] = {}
_TICKETS: dict[str, dict] = {}


def linuxdo_configured() -> bool:
    return bool(config.linuxdo_client_id() and config.linuxdo_client_secret())


def clear_oauth_state() -> None:
    """清理内存态 state/ticket（测试用）。"""
    with _LOCK:
        _STATES.clear()
        _TICKETS.clear()


def _prune_expired(now: float) -> None:
    for k in [key for key, val in _STATES.items() if val["expires_at"] < now]:
        _STATES.pop(k, None)
    for k in [key for key, val in _TICKETS.items() if val["expires_at"] < now]:
        _TICKETS.pop(k, None)


def _safe_return_to(raw: str | None) -> str:
    val = (raw or "/portfolio").strip()
    if not val.startswith("/") or val.startswith("//"):
        return "/portfolio"
    return val


def create_authorize_url(
    action: str = "login",
    bind_user_id: Optional[int] = None,
    return_to: str = "/portfolio",
) -> str:
    state = secrets.token_urlsafe(24)
    now = time.time()
    with _LOCK:
        _prune_expired(now)
        _STATES[state] = {
            "action": "bind" if action == "bind" and bind_user_id else "login",
            "bind_user_id": bind_user_id,
            "return_to": _safe_return_to(return_to),
            "expires_at": now + _STATE_TTL,
        }

    query = urlencode({
        "client_id": config.linuxdo_client_id(),
        "redirect_uri": config.linuxdo_redirect_uri(),
        "response_type": "code",
        "state": state,
    })
    return f"{AUTHORIZE_URL}?{query}"


def consume_state(state: str | None) -> dict | None:
    if not state:
        return None
    now = time.time()
    with _LOCK:
        _prune_expired(now)
        entry = _STATES.pop(state, None)
    if entry is None or entry["expires_at"] < now:
        return None
    return entry


def issue_ticket(user_id: int, username: str) -> str:
    ticket = secrets.token_urlsafe(24)
    now = time.time()
    with _LOCK:
        _prune_expired(now)
        _TICKETS[ticket] = {
            "user_id": int(user_id),
            "username": username,
            "expires_at": now + _TICKET_TTL,
        }
    return ticket


def consume_ticket(ticket: str | None) -> dict | None:
    if not ticket:
        return None
    now = time.time()
    with _LOCK:
        _prune_expired(now)
        entry = _TICKETS.pop(ticket, None)
    if entry is None or entry["expires_at"] < now:
        return None
    return entry


def _build_async_client_kwargs() -> dict:
    kwargs: dict = {"timeout": 15}
    proxy_url = config.linuxdo_proxy()
    if proxy_url:
        sig = inspect.signature(httpx.AsyncClient.__init__).parameters
        if "proxy" in sig:
            kwargs["proxy"] = proxy_url
        else:
            kwargs["proxies"] = proxy_url
    return kwargs


async def fetch_linuxdo_user(code: str) -> dict:
    """用授权码换取 access_token 并读取 Linux.do 用户资料（支持中转与代理）。"""
    api_base = config.linuxdo_api_base()
    token_url = f"{api_base}/oauth2/token"
    user_url = f"{api_base}/api/user"
    headers_base = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (compatible; EasyStock/2.0)",
    }

    async with httpx.AsyncClient(**_build_async_client_kwargs()) as client:
        token_resp = await client.post(
            token_url,
            data={
                "client_id": config.linuxdo_client_id(),
                "client_secret": config.linuxdo_client_secret(),
                "code": code,
                "redirect_uri": config.linuxdo_redirect_uri(),
                "grant_type": "authorization_code",
            },
            headers=headers_base,
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()
        access_token = str(token_data.get("access_token") or "")
        if not access_token:
            raise ValueError("未获取到 Linux.do access_token")

        user_resp = await client.get(
            user_url,
            headers={
                **headers_base,
                "Authorization": f"Bearer {access_token}",
            },
        )
        user_resp.raise_for_status()
        return user_resp.json()
