"""持仓/关注快讯 Bark 推送配置与巡检引擎。

遵循 background-loop-guidelines：
- 仅在有用户开启推送时才拉取快讯（零配置零额外流量）；
- 跨源文本去重与每日推送上限均落 SQLite，仅 delivered=1 计入配额；
- 重启后不重复推送同一条快讯，单用户/单条异常隔离不拖垮循环。
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable

from services import alert_settings, bark, news
from services.db import get_conn

logger = logging.getLogger(__name__)

_SHANGHAI_TZ = timezone(timedelta(hours=8))

PUSH_SCOPES: tuple[str, ...] = ("holdings", "holdings_and_watchlist", "all_tracked")
DEFAULT_PUSH_SETTINGS: dict = {
    "enabled": False,
    "scope": "holdings",
    "important_only": True,
    "daily_cap": 10,
    "sound": "newsflash",
}

_PUSH_GROUP = "持仓快讯"
_DEFAULT_INTERVAL_SECONDS = 120.0
_monitor_task: asyncio.Task | None = None


def _now_shanghai() -> datetime:
    return datetime.now(tz=_SHANGHAI_TZ)


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS news_push_settings (
                user_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                scope TEXT NOT NULL DEFAULT 'holdings',
                important_only INTEGER NOT NULL DEFAULT 1,
                daily_cap INTEGER NOT NULL DEFAULT 10,
                sound TEXT NOT NULL DEFAULT 'newsflash',
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS news_push_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                news_id TEXT NOT NULL,
                dedup_key TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                stock_code TEXT NOT NULL,
                stock_name TEXT NOT NULL,
                title TEXT NOT NULL,
                source_label TEXT NOT NULL,
                delivered INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_news_push_events_user_day "
            "ON news_push_events(user_id, trade_date, delivered)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_news_push_events_dedup "
            "ON news_push_events(user_id, dedup_key)"
        )


def _row_to_settings(row) -> dict:
    if row is None:
        return dict(DEFAULT_PUSH_SETTINGS)
    scope = row["scope"] if row["scope"] in PUSH_SCOPES else DEFAULT_PUSH_SETTINGS["scope"]
    sound = row["sound"] if row["sound"] in alert_settings.BARK_SOUNDS else DEFAULT_PUSH_SETTINGS["sound"]
    return {
        "enabled": bool(row["enabled"]),
        "scope": scope,
        "important_only": bool(row["important_only"]),
        "daily_cap": int(row["daily_cap"] or DEFAULT_PUSH_SETTINGS["daily_cap"]),
        "sound": sound,
    }


def get_settings(user_id: int) -> dict:
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT enabled, scope, important_only, daily_cap, sound "
            "FROM news_push_settings WHERE user_id=?",
            (user_id,),
        ).fetchone()
    return _row_to_settings(row)


def save_settings(user_id: int, partial: dict) -> dict:
    current = get_settings(user_id)
    updated = dict(current)

    for key, value in partial.items():
        if value is None:
            continue
        if key == "enabled":
            if not isinstance(value, bool):
                raise ValueError("enabled 应为布尔值")
            updated["enabled"] = value
        elif key == "scope":
            if value not in PUSH_SCOPES:
                raise ValueError(f"scope 仅支持 {' / '.join(PUSH_SCOPES)}")
            updated["scope"] = value
        elif key == "important_only":
            if not isinstance(value, bool):
                raise ValueError("important_only 应为布尔值")
            updated["important_only"] = value
        elif key == "daily_cap":
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 30:
                raise ValueError("daily_cap 需在 1~30 条之间")
            updated["daily_cap"] = value
        elif key == "sound":
            sound = str(value).strip()
            if sound not in alert_settings.BARK_SOUNDS:
                raise ValueError(f"未知铃声: {sound}")
            updated["sound"] = sound
        else:
            raise ValueError(f"未知配置项: {key}")

    now_str = _now_shanghai().strftime("%Y-%m-%d %H:%M:%S")
    init_db()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO news_push_settings
               (user_id, enabled, scope, important_only, daily_cap, sound, updated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET
                 enabled=excluded.enabled,
                 scope=excluded.scope,
                 important_only=excluded.important_only,
                 daily_cap=excluded.daily_cap,
                 sound=excluded.sound,
                 updated_at=excluded.updated_at""",
            (
                user_id,
                1 if updated["enabled"] else 0,
                updated["scope"],
                1 if updated["important_only"] else 0,
                updated["daily_cap"],
                updated["sound"],
                now_str,
            ),
        )
    return updated


def count_delivered_today(user_id: int, trade_date: str) -> int:
    init_db()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM news_push_events "
            "WHERE user_id=? AND trade_date=? AND delivered=1",
            (user_id, trade_date),
        ).fetchone()
    return int(row["cnt"] or 0) if row else 0


def list_recent_events(user_id: int, limit: int = 15) -> list[dict]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, news_id, trade_date, stock_code, stock_name, title, "
            "source_label, delivered, created_at "
            "FROM news_push_events WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "news_id": r["news_id"],
            "trade_date": r["trade_date"],
            "stock_code": r["stock_code"],
            "stock_name": r["stock_name"],
            "title": r["title"],
            "source_label": r["source_label"],
            "delivered": bool(r["delivered"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def send_test_push(user_id: int, push_fn: Callable[..., bool] | None = None) -> dict:
    if not bark.bark_configured():
        return {"ok": False, "message": "服务端尚未配置 BARK_KEY，无法发送测试推送"}
    cfg = get_settings(user_id)
    sender = push_fn or bark.send_bark
    ok = sender(
        "[持仓快讯测试] EasyStock 推送连接正常",
        "后续命中持仓或自选的重要快讯将通过此通道实时提醒。",
        sound=cfg["sound"] or None,
        group=_PUSH_GROUP,
    )
    if ok:
        return {"ok": True, "message": "测试推送已发出，请在手机端查收"}
    return {"ok": False, "message": "Bark 推送请求失败，请检查 BARK_KEY 或网络连通性"}


def _already_delivered(user_id: int, news_id: str, dedup_key: str) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM news_push_events "
            "WHERE user_id=? AND (news_id=? OR dedup_key=?) AND delivered=1 LIMIT 1",
            (user_id, news_id, dedup_key),
        ).fetchone()
    return row is not None


def _record_event(
    user_id: int,
    news_id: str,
    dedup_key: str,
    trade_date: str,
    stock_code: str,
    stock_name: str,
    title: str,
    source_label: str,
    delivered: bool,
    created_at: str,
) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO news_push_events
               (user_id, news_id, dedup_key, trade_date, stock_code, stock_name,
                title, source_label, delivered, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                user_id,
                news_id,
                dedup_key,
                trade_date,
                stock_code,
                stock_name,
                title,
                source_label,
                1 if delivered else 0,
                created_at,
            ),
        )


def evaluate_and_push_once(
    *,
    now_fn: Callable[[], datetime] | None = None,
    feed_fn: Callable[..., dict] | None = None,
    push_fn: Callable[..., bool] | None = None,
    max_age_seconds: int = 1800,
) -> dict:
    """执行一轮持仓快讯推送巡检。"""
    init_db()
    owner_id = bark.get_owner_user_id()
    if owner_id is not None and not bark.is_news_push_enabled():
        return {"users": 0, "pushed": 0, "skipped": 0}
    with get_conn() as conn:
        if owner_id is not None:
            enabled_rows = conn.execute(
                "SELECT user_id, enabled, scope, important_only, daily_cap, sound "
                "FROM news_push_settings WHERE user_id = ? AND enabled = 1",
                (owner_id,),
            ).fetchall()
        else:
            enabled_rows = conn.execute(
                "SELECT user_id, enabled, scope, important_only, daily_cap, sound "
                "FROM news_push_settings WHERE enabled = 1"
            ).fetchall()

    if not enabled_rows:
        return {"users": 0, "pushed": 0, "skipped": 0}

    now = (now_fn or _now_shanghai)()
    if now.tzinfo is None:
        now = now.replace(tzinfo=_SHANGHAI_TZ)
    else:
        now = now.astimezone(_SHANGHAI_TZ)
    today = now.strftime("%Y-%m-%d")
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    now_ts = int(now.timestamp())

    fetcher = feed_fn or news.get_news_feed
    sender = push_fn or bark.send_bark

    feed = fetcher(source="all", limit=60)
    raw_items = list(feed.get("items") or [])
    if not raw_items:
        return {"users": len(enabled_rows), "pushed": 0, "skipped": 0}

    # 按时间升序处理，保证同时到达的多条新闻按先后顺序推送
    raw_items.sort(key=lambda it: int(it.get("timestamp") or 0))

    total_pushed = 0
    total_skipped = 0

    for row in enabled_rows:
        uid = int(row["user_id"])
        cfg = _row_to_settings(row)
        try:
            tracked = news.get_user_tracked_stocks(uid, scope=cfg["scope"])
            if not tracked:
                continue
            delivered_today = count_delivered_today(uid, today)

            for item in raw_items:
                try:
                    ts = int(item.get("timestamp") or 0)
                    if ts < now_ts - max_age_seconds or ts > now_ts + 300:
                        total_skipped += 1
                        continue
                    if delivered_today >= cfg["daily_cap"]:
                        total_skipped += 1
                        continue
                    if cfg["important_only"] and item.get("importance") != "high":
                        total_skipped += 1
                        continue

                    matched = news.match_item_against_tracked(item, tracked)
                    if not matched:
                        continue

                    news_id = str(item.get("id") or "")
                    dedup_key = news.item_dedup_key(item)
                    if _already_delivered(uid, news_id, dedup_key):
                        total_skipped += 1
                        continue

                    primary = matched[0]
                    rel = (primary.get("relations") or ["关注"])[0]
                    headline = (item.get("title") or item.get("summary") or "").strip()
                    title = f"[{rel}快讯] {primary['name']}({primary['code']})"
                    body = f"[{item.get('source_label', '')}] {headline[:120]}"
                    url = bark.stock_url(primary["code"])

                    ok = bool(
                        sender(
                            title,
                            body,
                            sound=cfg["sound"] or None,
                            url=url or None,
                            group=_PUSH_GROUP,
                        )
                    )
                    _record_event(
                        uid,
                        news_id,
                        dedup_key,
                        today,
                        primary["code"],
                        primary["name"],
                        headline[:160],
                        str(item.get("source_label") or ""),
                        ok,
                        now_str,
                    )
                    if ok:
                        delivered_today += 1
                        total_pushed += 1
                except Exception as item_exc:
                    logger.warning("持仓快讯单条评估异常（user=%s）：%s", uid, item_exc)
        except Exception as user_exc:
            logger.warning("持仓快讯用户巡检异常（user=%s）：%s", uid, user_exc)

    return {"users": len(enabled_rows), "pushed": total_pushed, "skipped": total_skipped}


class NewsPushEngine:
    """持仓/关注快讯 Bark 推送异步后台循环。"""

    def __init__(
        self,
        *,
        now_fn: Callable[[], datetime] | None = None,
        feed_fn: Callable[..., dict] | None = None,
        push_fn: Callable[..., bool] | None = None,
        sleep_fn: Callable[[float], asyncio.Future] | None = None,
        interval_seconds: float = _DEFAULT_INTERVAL_SECONDS,
    ):
        self._now_fn = now_fn or _now_shanghai
        self._feed_fn = feed_fn or news.get_news_feed
        self._push_fn = push_fn or bark.send_bark
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._interval = interval_seconds

    async def run(self, max_ticks: int | None = None) -> None:
        ticks = 0
        while max_ticks is None or ticks < max_ticks:
            try:
                await asyncio.to_thread(
                    evaluate_and_push_once,
                    now_fn=self._now_fn,
                    feed_fn=self._feed_fn,
                    push_fn=self._push_fn,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("持仓快讯推送循环单轮异常：%s", exc)
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            await self._sleep_fn(self._interval)


def start_monitor() -> asyncio.Task:
    """startup：拉起持仓快讯推送循环（幂等）。"""
    global _monitor_task
    if _monitor_task is None or _monitor_task.done():
        _monitor_task = asyncio.create_task(NewsPushEngine().run())
    return _monitor_task


async def stop_monitor() -> None:
    """shutdown：cancel 并等待循环退出。"""
    global _monitor_task
    task, _monitor_task = _monitor_task, None
    if task is None or task.done():
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
