"""Bark 推送客户端（iOS，https://bark.day.app），支持后台热配置与单账号归属绑定。

请求形态：``GET {endpoint}/{key}/{title}/{body}?group=…&sound=…&url=…``，
path 段全部 percent-encode（标题/正文里的 ``/`` ``？`` 等不会破坏 URL 结构）。

- 优先读取 `admin_config` 中的 Bark 通道配置，未配置时回退 `.env` 的 `BARK_KEY` / `APP_BASE_URL`；
- 后台所有定时/触发推送严格绑定唯一的 `owner_user_id`（管理员在后台选定的账号），
  不会对其他注册用户触发推送。
"""
from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import quote, urlparse

import requests

from config import APP_BASE_URL, BARK_KEY
from services import db

logger = logging.getLogger(__name__)

BARK_ENDPOINT = "https://api.day.app"
TIMEOUT_SECONDS = 5
MAX_ATTEMPTS = 3
RETRY_INTERVAL_SECONDS = 2.0

_SHANGHAI_TZ = timezone(timedelta(hours=8))

# admin_config 键名
_CFG_KEY = "bark_key"
_CFG_SERVER_URL = "bark_server_url"
_CFG_APP_BASE_URL = "bark_app_base_url"
_CFG_OWNER_USER_ID = "bark_owner_user_id"
_CFG_ALERTS_ENABLED = "bark_alerts_enabled"
_CFG_NEWS_ENABLED = "bark_news_enabled"

# transport: 与 requests.get 同签名的可注入网络函数
Transport = Callable[..., requests.Response]


def _read_admin_config(keys: tuple[str, ...]) -> dict[str, str]:
    if not keys:
        return {}
    placeholders = ",".join("?" for _ in keys)
    try:
        with db.get_conn() as conn:
            rows = conn.execute(
                f"SELECT key, value FROM admin_config WHERE key IN ({placeholders})",
                keys,
            ).fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}
    except sqlite3.OperationalError:
        return {}


def _write_admin_config(entries: dict[str, str]) -> None:
    if not entries:
        return
    now_str = datetime.now(tz=_SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S")
    with db.get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS admin_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        for key, value in entries.items():
            conn.execute(
                """INSERT INTO admin_config (key, value, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                     value=excluded.value,
                     updated_at=excluded.updated_at""",
                (key, value, now_str),
            )


def _delete_admin_config(keys: tuple[str, ...]) -> None:
    if not keys:
        return
    placeholders = ",".join("?" for _ in keys)
    try:
        with db.get_conn() as conn:
            conn.execute(
                f"DELETE FROM admin_config WHERE key IN ({placeholders})",
                keys,
            )
    except sqlite3.OperationalError:
        return


def mask_bark_key(key: str) -> str:
    raw = (key or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return raw[:2] + "*" * max(len(raw) - 4, 2) + raw[-2:]
    return raw[:4] + "****" + raw[-4:]


def parse_bark_input(raw: str, server_url: str = "") -> tuple[str, str]:
    """支持直接填 Bark Key 或完整推送 URL（如 https://api.day.app/xxx/）。

    返回 (endpoint, key)。校验失败抛 ValueError。
    """
    text = (raw or "").strip()
    base = (server_url or "").strip().rstrip("/") or BARK_ENDPOINT
    if text.lower().startswith(("http://", "https://")):
        parsed = urlparse(text)
        if not parsed.netloc:
            raise ValueError("Bark URL 格式不正确")
        endpoint = f"{parsed.scheme}://{parsed.netloc}"
        parts = [seg for seg in parsed.path.split("/") if seg]
        if not parts:
            raise ValueError("Bark URL 中缺少 Key")
        return endpoint, parts[0].strip()
    if base:
        parsed_base = urlparse(base)
        if parsed_base.scheme not in ("http", "https") or not parsed_base.netloc:
            raise ValueError("Bark 服务地址需以 http:// 或 https:// 开头")
        base = f"{parsed_base.scheme}://{parsed_base.netloc}"
    return base, text.strip("/")


def get_effective_endpoint_and_key() -> tuple[str, str]:
    """返回生效的 (endpoint, key)。DB 配置优先，未设置时回退模块环境变量。"""
    cfg = _read_admin_config((_CFG_KEY, _CFG_SERVER_URL))
    endpoint = (cfg.get(_CFG_SERVER_URL) or "").strip().rstrip("/") or BARK_ENDPOINT
    if _CFG_KEY in cfg:
        return endpoint, cfg[_CFG_KEY].strip()
    return endpoint, BARK_KEY.strip()


def get_effective_app_base_url() -> str:
    cfg = _read_admin_config((_CFG_APP_BASE_URL,))
    if _CFG_APP_BASE_URL in cfg:
        return cfg[_CFG_APP_BASE_URL].strip().rstrip("/")
    return APP_BASE_URL.strip().rstrip("/")


def bark_configured() -> bool:
    """是否已配置有效的 Bark Key。"""
    _, key = get_effective_endpoint_and_key()
    return bool(key)


def stock_url(code: str) -> str:
    """推送跳转链接：``{APP_BASE_URL}/stock/{code}``；未配置返回空。"""
    base = get_effective_app_base_url()
    return f"{base}/stock/{code}" if base else ""


def get_owner_user_id() -> int | None:
    """解析后台推送唯一绑定的前台账号 ID。"""
    cfg = _read_admin_config((_CFG_OWNER_USER_ID,))
    raw_id = (cfg.get(_CFG_OWNER_USER_ID) or "").strip()
    try:
        with db.get_conn() as conn:
            if raw_id:
                try:
                    uid = int(raw_id)
                except ValueError:
                    uid = 0
                if uid > 0:
                    row = conn.execute("SELECT id FROM users WHERE id=?", (uid,)).fetchone()
                    if row:
                        return int(row["id"])
            row = conn.execute(
                "SELECT id FROM users WHERE is_admin=1 ORDER BY id LIMIT 1"
            ).fetchone()
            if row:
                return int(row["id"])
            row = conn.execute(
                "SELECT id FROM users WHERE username='admin' LIMIT 1"
            ).fetchone()
            if row:
                return int(row["id"])
            row = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
            if row:
                return int(row["id"])
    except sqlite3.OperationalError:
        return None
    return None


def is_alerts_push_enabled() -> bool:
    cfg = _read_admin_config((_CFG_ALERTS_ENABLED,))
    if _CFG_ALERTS_ENABLED in cfg:
        return cfg[_CFG_ALERTS_ENABLED] != "0"
    return True


def is_news_push_enabled() -> bool:
    cfg = _read_admin_config((_CFG_NEWS_ENABLED,))
    if _CFG_NEWS_ENABLED in cfg:
        return cfg[_CFG_NEWS_ENABLED] != "0"
    return True


def get_public_config() -> dict:
    """供管理后台展示的 Bark 通道配置（Key 掩码脱敏）。"""
    cfg = _read_admin_config(
        (_CFG_KEY, _CFG_SERVER_URL, _CFG_APP_BASE_URL, _CFG_OWNER_USER_ID, _CFG_ALERTS_ENABLED)
    )
    endpoint, key = get_effective_endpoint_and_key()
    if _CFG_KEY in cfg:
        key_source = "db" if key else "none"
    elif BARK_KEY.strip():
        key_source = "env"
    else:
        key_source = "none"

    app_base_url = get_effective_app_base_url()
    owner_user_id = get_owner_user_id()

    users: list[dict] = []
    try:
        with db.get_conn() as conn:
            rows = conn.execute(
                """SELECT u.id, u.username,
                          (SELECT COUNT(*) FROM holdings h WHERE h.user_id=u.id AND h.shares > 0) AS holdings_count,
                          (SELECT COUNT(DISTINCT gs.code) FROM groups g
                             JOIN group_stocks gs ON gs.group_id=g.id
                            WHERE g.user_id=u.id) AS group_stock_count
                     FROM users u ORDER BY u.id"""
            ).fetchall()
            users = [
                {
                    "id": int(r["id"]),
                    "username": r["username"],
                    "holdings_count": int(r["holdings_count"] or 0),
                    "group_stock_count": int(r["group_stock_count"] or 0),
                }
                for r in rows
            ]
    except sqlite3.OperationalError:
        users = []

    return {
        "server_url": endpoint,
        "has_bark_key": bool(key),
        "bark_key_masked": mask_bark_key(key),
        "key_source": key_source,
        "app_base_url": app_base_url,
        "owner_user_id": owner_user_id,
        "alerts_push_enabled": is_alerts_push_enabled(),
        "users": users,
    }


def save_channel_config(payload: dict) -> dict:
    """保存 Bark 通道与归属账号配置。"""
    updates: dict[str, str] = {}
    deletes: list[str] = []

    server_url = payload.get("server_url")
    if server_url is not None:
        cleaned = str(server_url).strip().rstrip("/")
        if cleaned:
            parsed = urlparse(cleaned)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("Bark 服务地址需以 http:// 或 https:// 开头")
            updates[_CFG_SERVER_URL] = f"{parsed.scheme}://{parsed.netloc}"
        else:
            updates[_CFG_SERVER_URL] = BARK_ENDPOINT

    if payload.get("clear_bark_key"):
        updates[_CFG_KEY] = ""
    elif payload.get("bark_key") is not None:
        raw_key = str(payload.get("bark_key") or "").strip()
        if raw_key:
            endpoint, key = parse_bark_input(raw_key, updates.get(_CFG_SERVER_URL, ""))
            if not key:
                raise ValueError("Bark Key 不能为空")
            updates[_CFG_KEY] = key
            if raw_key.lower().startswith(("http://", "https://")) or server_url is not None:
                updates[_CFG_SERVER_URL] = endpoint

    if payload.get("app_base_url") is not None:
        raw_base = str(payload.get("app_base_url") or "").strip().rstrip("/")
        if raw_base:
            parsed = urlparse(raw_base)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("跳转域名需以 http:// 或 https:// 开头")
            updates[_CFG_APP_BASE_URL] = raw_base
        else:
            updates[_CFG_APP_BASE_URL] = ""

    if payload.get("owner_user_id") is not None:
        try:
            uid = int(payload["owner_user_id"])
        except (TypeError, ValueError):
            raise ValueError("归属账号 ID 无效")
        with db.get_conn() as conn:
            exists = conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone()
        if not exists:
            raise ValueError("所选归属账号不存在")
        updates[_CFG_OWNER_USER_ID] = str(uid)

    if payload.get("alerts_push_enabled") is not None:
        if not isinstance(payload["alerts_push_enabled"], bool):
            raise ValueError("alerts_push_enabled 应为布尔值")
        updates[_CFG_ALERTS_ENABLED] = "1" if payload["alerts_push_enabled"] else "0"

    if payload.get("news_push_enabled") is not None:
        if not isinstance(payload["news_push_enabled"], bool):
            raise ValueError("news_push_enabled 应为布尔值")
        updates[_CFG_NEWS_ENABLED] = "1" if payload["news_push_enabled"] else "0"

    if updates:
        _write_admin_config(updates)
    if deletes:
        _delete_admin_config(tuple(deletes))
    return get_public_config()


def send_bark(
    title: str,
    body: str,
    *,
    sound: str | None = None,
    url: str | None = None,
    group: str = "盯盘",
    transport: Transport | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    endpoint_override: str | None = None,
    key_override: str | None = None,
) -> bool:
    """发一条 Bark 推送。成功返回 True；未配置 key / 重试后仍败返回 False（不抛异常）。

    调用方（引擎/路由）自行决定是否丢线程池——本函数是阻塞 IO。
    """
    eff_endpoint, eff_key = get_effective_endpoint_and_key()
    if key_override is not None:
        parsed_ep, parsed_key = parse_bark_input(key_override, endpoint_override or eff_endpoint)
        endpoint = parsed_ep
        key = parsed_key
    else:
        endpoint = (endpoint_override or "").strip().rstrip("/") or eff_endpoint
        key = eff_key

    if not key:
        logger.debug("Bark 推送静默禁用：BARK_KEY 未配置（title=%r）", title)
        return False
    path = f"{endpoint}/{quote(key, safe='')}/{quote(str(title), safe='')}/{quote(str(body), safe='')}"
    params: dict[str, str] = {"group": group}
    if sound:
        params["sound"] = sound
    if url:
        params["url"] = url
    fetch = transport or requests.get
    sleep = sleep_fn or time.sleep
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = fetch(path, params=params, timeout=TIMEOUT_SECONDS)
            if resp.status_code == 200:
                return True
            logger.warning("Bark 推送第 %d/%d 次失败：HTTP %s（title=%r）",
                           attempt, MAX_ATTEMPTS, resp.status_code, title)
        except Exception as exc:
            logger.warning("Bark 推送第 %d/%d 次异常：%s（title=%r）",
                           attempt, MAX_ATTEMPTS, exc, title)
        if attempt < MAX_ATTEMPTS:
            sleep(RETRY_INTERVAL_SECONDS)
    logger.error("Bark 推送重试 %d 次后仍失败，放弃（title=%r）", MAX_ATTEMPTS, title)
    return False
