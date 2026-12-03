"""管理员端服务 — 独立鉴权、注册开关、用户活跃时长统计、用户持仓与 AI 用量透视。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import config
from services import astock, fund, groups, llm_config, portfolio
from services.db import get_conn

_SHANGHAI_TZ = timezone(timedelta(hours=8))
_ADMIN_TOKEN_TTL = 7 * 24 * 3600
_LOGIN_WINDOW_SEC = 15 * 60
_LOGIN_MAX_FAILS = 5
_ONLINE_WINDOW_SEC = 180

_AUTH_LOCK = threading.Lock()
_LOGIN_FAILURES: dict[str, list[float]] = {}


class AdminRateLimitError(Exception):
    pass


def _now_shanghai(now: Optional[datetime] = None) -> datetime:
    dt = now or datetime.now(tz=_SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_SHANGHAI_TZ)
    return dt.astimezone(_SHANGHAI_TZ)


def clear_login_attempts() -> None:
    """清空登录失败计数（测试用）。"""
    with _AUTH_LOCK:
        _LOGIN_FAILURES.clear()


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS admin_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS admin_sessions (
                token TEXT PRIMARY KEY,
                expires_at REAL NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS user_activity_daily (
                user_id INTEGER NOT NULL,
                stat_date TEXT NOT NULL,
                active_seconds INTEGER NOT NULL DEFAULT 0,
                heartbeat_count INTEGER NOT NULL DEFAULT 0,
                last_active_at TEXT NOT NULL,
                last_path TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (user_id, stat_date)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_activity_date "
            "ON user_activity_daily(stat_date, last_active_at DESC)"
        )


def _hash_admin_pw(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", pw.encode("utf-8"), bytes.fromhex(salt), 100_000
    ).hex()


def _get_config_val(key: str) -> Optional[str]:
    try:
        init_db()
        with get_conn() as conn:
            row = conn.execute(
                "SELECT value FROM admin_config WHERE key=?", (key,)
            ).fetchone()
        return str(row["value"]) if row else None
    except sqlite3.OperationalError:
        return None


def _set_config_val(key: str, value: str) -> None:
    now_str = _now_shanghai().strftime("%Y-%m-%d %H:%M:%S")
    init_db()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO admin_config (key, value, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                 value=excluded.value,
                 updated_at=excluded.updated_at""",
            (key, value, now_str),
        )


def password_source() -> str:
    if _get_config_val("password_hash") and _get_config_val("password_salt"):
        return "db"
    if config.admin_password_env():
        return "env"
    return "unconfigured"


def verify_admin_password(password: str) -> bool:
    pw = str(password or "")
    if not pw:
        return False
    db_hash = _get_config_val("password_hash")
    db_salt = _get_config_val("password_salt")
    if db_hash and db_salt:
        return hmac.compare_digest(_hash_admin_pw(pw, db_salt), db_hash)
    env_pw = config.admin_password_env()
    if not env_pw:
        return False
    return hmac.compare_digest(pw, env_pw)


def check_login_rate_limit(client_ip: str) -> None:
    now = time.time()
    with _AUTH_LOCK:
        hits = [ts for ts in _LOGIN_FAILURES.get(client_ip, []) if now - ts < _LOGIN_WINDOW_SEC]
        _LOGIN_FAILURES[client_ip] = hits
        if len(hits) >= _LOGIN_MAX_FAILS:
            raise AdminRateLimitError("管理员密码连续错误次数过多，请 15 分钟后再试")


def record_login_failure(client_ip: str) -> None:
    now = time.time()
    with _AUTH_LOCK:
        hits = [ts for ts in _LOGIN_FAILURES.get(client_ip, []) if now - ts < _LOGIN_WINDOW_SEC]
        hits.append(now)
        _LOGIN_FAILURES[client_ip] = hits


def clear_login_failure(client_ip: str) -> None:
    with _AUTH_LOCK:
        _LOGIN_FAILURES.pop(client_ip, None)


def create_admin_session() -> str:
    init_db()
    token = secrets.token_urlsafe(32)
    expires_at = time.time() + _ADMIN_TOKEN_TTL
    created_at = _now_shanghai().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO admin_sessions (token, expires_at, created_at) VALUES (?, ?, ?)",
            (token, expires_at, created_at),
        )
    return token


def resolve_admin_token(token: Optional[str]) -> bool:
    if not token:
        return False
    init_db()
    now = time.time()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT expires_at FROM admin_sessions WHERE token=?", (token,)
        ).fetchone()
        if row is None:
            return False
        if now > float(row["expires_at"]):
            conn.execute("DELETE FROM admin_sessions WHERE token=?", (token,))
            return False
        return True


def revoke_admin_token(token: str) -> None:
    init_db()
    with get_conn() as conn:
        conn.execute("DELETE FROM admin_sessions WHERE token=?", (token,))


def revoke_all_admin_sessions(keep_token: Optional[str] = None) -> None:
    init_db()
    with get_conn() as conn:
        if keep_token:
            conn.execute("DELETE FROM admin_sessions WHERE token != ?", (keep_token,))
        else:
            conn.execute("DELETE FROM admin_sessions")


def change_admin_password(
    old_password: str,
    new_password: str,
    keep_token: Optional[str] = None,
) -> None:
    if not verify_admin_password(old_password):
        raise ValueError("当前管理员密码不正确")
    new_pw = str(new_password or "")
    if len(new_pw) < 6:
        raise ValueError("新密码至少需要 6 位")
    salt = secrets.token_hex(16)
    pw_hash = _hash_admin_pw(new_pw, salt)
    _set_config_val("password_salt", salt)
    _set_config_val("password_hash", pw_hash)
    revoke_all_admin_sessions(keep_token=keep_token)


def is_registration_enabled() -> bool:
    val = _get_config_val("registration_enabled")
    if val is None:
        return True
    return val != "0"


def set_registration_enabled(enabled: bool) -> bool:
    _set_config_val("registration_enabled", "1" if enabled else "0")
    return is_registration_enabled()


def record_user_heartbeat(
    user_id: int,
    path: str = "",
    seconds: int = 60,
    now: Optional[datetime] = None,
) -> dict:
    """记录前端活跃心跳：过滤 <20s 重复脉冲，累加每日有效活跃时长。"""
    dt = _now_shanghai(now)
    stat_date = dt.strftime("%Y-%m-%d")
    now_str = dt.strftime("%Y-%m-%d %H:%M:%S")
    clamped = max(15, min(int(seconds or 60), 60))
    clean_path = str(path or "").strip()[:120]

    init_db()
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO user_activity_daily
               (user_id, stat_date, active_seconds, heartbeat_count, last_active_at, last_path)
               VALUES (?, ?, ?, 1, ?, ?)""",
            (user_id, stat_date, clamped, now_str, clean_path),
        )
        if cur.rowcount == 1:
            return {
                "stat_date": stat_date,
                "active_seconds": clamped,
                "counted": True,
            }
        row = conn.execute(
            "SELECT active_seconds, heartbeat_count, last_active_at "
            "FROM user_activity_daily WHERE user_id=? AND stat_date=?",
            (user_id, stat_date),
        ).fetchone()

        try:
            prev_dt = datetime.strptime(row["last_active_at"], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=_SHANGHAI_TZ
            )
            gap = (dt - prev_dt).total_seconds()
        except Exception:
            gap = 999.0

        if gap < 20.0:
            conn.execute(
                "UPDATE user_activity_daily SET last_path=? WHERE user_id=? AND stat_date=?",
                (clean_path, user_id, stat_date),
            )
            return {
                "stat_date": stat_date,
                "active_seconds": int(row["active_seconds"] or 0),
                "counted": False,
            }

        new_seconds = int(row["active_seconds"] or 0) + clamped
        new_count = int(row["heartbeat_count"] or 0) + 1
        conn.execute(
            """UPDATE user_activity_daily
               SET active_seconds=?, heartbeat_count=?, last_active_at=?, last_path=?
               WHERE user_id=? AND stat_date=?""",
            (new_seconds, new_count, now_str, clean_path, user_id, stat_date),
        )
        return {
            "stat_date": stat_date,
            "active_seconds": new_seconds,
            "counted": True,
        }


def _is_online(last_active_at: str, now: datetime) -> bool:
    if not last_active_at:
        return False
    try:
        dt = datetime.strptime(last_active_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=_SHANGHAI_TZ)
    except ValueError:
        return False
    return 0 <= (now - dt).total_seconds() <= _ONLINE_WINDOW_SEC


def _safe_rows(sql: str, params: tuple = ()) -> list:
    try:
        with get_conn() as conn:
            return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def list_users_overview(
    q: str = "",
    sort: str = "last_active",
    now: Optional[datetime] = None,
) -> list[dict]:
    init_db()
    dt = _now_shanghai(now)
    today = dt.strftime("%Y-%m-%d")
    week_start = (dt - timedelta(days=6)).strftime("%Y-%m-%d")

    users_rows = _safe_rows(
        "SELECT id, username, display_name, phone, email, linuxdo_id, linuxdo_username, is_admin, created_at "
        "FROM users ORDER BY id ASC"
    )
    if not users_rows:
        users_rows = _safe_rows(
            "SELECT id, username, display_name, phone, email, linuxdo_id, is_admin, created_at "
            "FROM users ORDER BY id ASC"
        )
    if not users_rows:
        users_rows = _safe_rows(
            "SELECT id, username, created_at FROM users ORDER BY id ASC"
        )
    if not users_rows:
        return []

    act_rows = _safe_rows(
        """SELECT user_id,
                  COALESCE(SUM(CASE WHEN stat_date = ? THEN active_seconds ELSE 0 END), 0) AS today_seconds,
                  COALESCE(SUM(CASE WHEN stat_date >= ? THEN active_seconds ELSE 0 END), 0) AS week_seconds,
                  COALESCE(SUM(active_seconds), 0) AS total_seconds,
                  COUNT(*) AS active_days,
                  MAX(last_active_at) AS last_active_at
           FROM user_activity_daily
           GROUP BY user_id""",
        (today, week_start),
    )
    act_map = {int(r["user_id"]): dict(r) for r in act_rows}

    last_path_rows = _safe_rows(
        """SELECT d1.user_id, d1.last_path
           FROM user_activity_daily d1
           JOIN (
             SELECT user_id, MAX(last_active_at) AS max_ts
             FROM user_activity_daily
             GROUP BY user_id
           ) d2 ON d1.user_id = d2.user_id AND d1.last_active_at = d2.max_ts"""
    )
    last_path_map = {int(r["user_id"]): r["last_path"] for r in last_path_rows}

    holdings_map = {
        int(r["user_id"]): int(r["cnt"] or 0)
        for r in _safe_rows(
            "SELECT user_id, COUNT(*) AS cnt FROM holdings "
            "WHERE shares > 0 AND user_id IS NOT NULL GROUP BY user_id"
        )
    }
    funds_map = {
        int(r["user_id"]): int(r["cnt"] or 0)
        for r in _safe_rows(
            "SELECT user_id, COUNT(*) AS cnt FROM fund_holdings GROUP BY user_id"
        )
    }
    trades_map = {
        int(r["user_id"]): int(r["cnt"] or 0)
        for r in _safe_rows(
            "SELECT user_id, COUNT(*) AS cnt FROM portfolio_trades "
            "WHERE user_id IS NOT NULL GROUP BY user_id"
        )
    }
    watch_map = {
        int(r["user_id"]): int(r["cnt"] or 0)
        for r in _safe_rows(
            "SELECT g.user_id, COUNT(DISTINCT gs.code) AS cnt "
            "FROM groups g JOIN group_stocks gs ON gs.group_id = g.id "
            "GROUP BY g.user_id"
        )
    }

    ai_map = llm_config.user_ai_stats_map(today)
    q_lower = (q or "").strip().lower()

    items: list[dict] = []
    for u in users_rows:
        uid = int(u["id"])
        username = str(u["username"] or "")
        u_dict = dict(u)
        display_name = str(u_dict.get("display_name") or "").strip() or username
        phone = str(u_dict.get("phone") or "").strip()
        email = str(u_dict.get("email") or "").strip()
        linuxdo_id = str(u_dict.get("linuxdo_id") or "").strip()
        linuxdo_username = str(u_dict.get("linuxdo_username") or "").strip()
        if q_lower and not any(
            q_lower in val.lower()
            for val in (username, display_name, phone, email, linuxdo_username)
            if val
        ):
            continue
        act = act_map.get(uid, {})
        last_active_at = str(act.get("last_active_at") or "")
        ai = ai_map.get(uid, {})
        items.append({
            "id": uid,
            "username": username,
            "display_name": display_name,
            "has_phone": bool(phone),
            "phone_masked": (f"{phone[:3]}****{phone[-4:]}" if len(phone) >= 7 else phone) if phone else "",
            "has_email": bool(email),
            "email_masked": (
                f"{email.split('@', 1)[0][:2]}***@{email.split('@', 1)[1]}"
                if "@" in email
                else email
            ) if email else "",
            "has_linuxdo": bool(linuxdo_id),
            "linuxdo_username": linuxdo_username,
            "is_admin": bool(int(u_dict.get("is_admin") or 0)),
            "created_at": str(u["created_at"] or ""),
            "online": _is_online(last_active_at, dt),
            "last_active_at": last_active_at,
            "last_path": str(last_path_map.get(uid) or ""),
            "today_seconds": int(act.get("today_seconds") or 0),
            "week_seconds": int(act.get("week_seconds") or 0),
            "total_seconds": int(act.get("total_seconds") or 0),
            "active_days": int(act.get("active_days") or 0),
            "holdings_count": holdings_map.get(uid, 0),
            "fund_count": funds_map.get(uid, 0),
            "trade_count": trades_map.get(uid, 0),
            "watchlist_count": watch_map.get(uid, 0),
            "ai_calls_total": int(ai.get("ai_calls_total") or 0),
            "ai_calls_today": int(ai.get("ai_calls_today") or 0),
            "ai_tokens_total": int(ai.get("ai_tokens_total") or 0),
            "last_ai_at": str(ai.get("last_ai_at") or ""),
        })

    if sort == "total_seconds":
        items.sort(key=lambda x: (x["total_seconds"], x["today_seconds"], x["id"]), reverse=True)
    elif sort == "ai_calls":
        items.sort(key=lambda x: (x["ai_calls_total"], x["ai_tokens_total"], x["id"]), reverse=True)
    elif sort == "holdings":
        items.sort(key=lambda x: (x["holdings_count"] + x["fund_count"], x["trade_count"], x["id"]), reverse=True)
    elif sort == "created_at":
        items.sort(key=lambda x: (x["created_at"], x["id"]), reverse=True)
    else:
        items.sort(key=lambda x: (x["online"], x["last_active_at"], x["created_at"], x["id"]), reverse=True)

    return items


def get_overview(now: Optional[datetime] = None) -> dict:
    dt = _now_shanghai(now)
    today = dt.strftime("%Y-%m-%d")
    users = list_users_overview(now=dt)
    ai_stats = llm_config.ai_summary_stats(today)
    cfg = llm_config.get_effective_config()

    return {
        "total_users": len(users),
        "active_today_users": sum(1 for u in users if u["today_seconds"] > 0),
        "online_users": sum(1 for u in users if u["online"]),
        "today_active_seconds": sum(u["today_seconds"] for u in users),
        "total_active_seconds": sum(u["total_seconds"] for u in users),
        "ai_calls_today": ai_stats["today_calls"],
        "ai_calls_total": ai_stats["total_calls"],
        "ai_tokens_today": ai_stats["today_tokens"],
        "ai_tokens_total": ai_stats["total_tokens"],
        "registration_enabled": is_registration_enabled(),
        "llm_provider": cfg["provider_name"],
        "llm_model": cfg["model"],
        "has_api_key": bool(cfg["api_key"]),
    }


def _inspect_stock_holdings(user_id: int) -> dict:
    try:
        holdings = portfolio.list_holdings(user_id)
    except sqlite3.OperationalError:
        holdings = []

    if not holdings:
        return {
            "rows": [],
            "summary": {
                "market_value": 0.0,
                "cost_value": 0.0,
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "today_pnl": 0.0,
            },
        }

    codes = list({h["code"] for h in holdings})
    try:
        quotes = astock.tencent_quote(codes) or {}
    except Exception:
        quotes = {}

    try:
        trade_stats = portfolio.trade_stats_by_code(user_id)
        today = portfolio.business_date()
        today_trades = portfolio.trades_by_date(user_id, today)
    except sqlite3.OperationalError:
        trade_stats = {}
        today = portfolio.business_date()
        today_trades = {}

    rows = []
    total_mv = total_cost = total_today = 0.0
    seen_codes: set[str] = set()
    for h in holdings:
        code = h["code"]
        first_for_code = code not in seen_codes
        seen_codes.add(code)
        info = quotes.get(code, {})
        stats = trade_stats.get(code, {}) if first_for_code else {}
        day = today_trades.get(code, {}) if first_for_code else {}
        price = float(info.get("price") or 0)
        last_close = float(info.get("last_close") or 0)
        shares = float(h.get("shares") or 0)
        cost = float(h.get("cost") or 0)

        mv = price * shares
        cost_val = cost * shares
        pnl = (mv - cost_val) if price else 0.0
        pnl_pct = ((price / cost - 1) * 100) if (price and cost) else 0.0

        buy_sh = float(day.get("buy_shares") or 0)
        buy_cash = float(day.get("buy_cash") or 0)
        sell_sh = float(day.get("sell_shares") or 0)
        sell_cash = float(day.get("sell_cash") or 0)
        if h.get("pnl_start_date") == today:
            buy_sh += float(h.get("pnl_start_shares") or 0)
            buy_cash += float(h.get("pnl_start_cash") or 0)
        prev_shares = shares + sell_sh - buy_sh
        today_pnl = (price * shares + sell_cash - buy_cash - last_close * prev_shares) if (price and last_close) else 0.0

        total_mv += mv
        total_cost += cost_val
        total_today += today_pnl

        rows.append({
            "id": h["id"],
            "code": h["code"],
            "name": info.get("name") or h.get("name") or h["code"],
            "cost": round(cost, 4),
            "shares": round(shares, 2),
            "price": round(price, 4),
            "change_pct": round(float(info.get("change_pct") or 0), 2),
            "market_value": round(mv, 2),
            "cost_value": round(cost_val, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "today_pnl": round(today_pnl, 2),
            "trade_count": int(stats.get("trade_count") or 0),
            "updated_at": str(h.get("updated_at") or ""),
        })

    total_pnl = total_mv - total_cost
    return {
        "rows": rows,
        "summary": {
            "market_value": round(total_mv, 2),
            "cost_value": round(total_cost, 2),
            "pnl": round(total_pnl, 2),
            "pnl_pct": round((total_pnl / total_cost * 100) if total_cost else 0.0, 2),
            "today_pnl": round(total_today, 2),
        },
    }


def _inspect_fund_holdings(user_id: int) -> list[dict]:
    try:
        holdings = fund.list_fund_holdings(user_id)
    except sqlite3.OperationalError:
        return []
    if not holdings:
        return []
    codes = sorted({h["code"] for h in holdings})
    try:
        valuations = fund.fund_valuations(codes) or {}
    except Exception:
        valuations = {}

    rows = []
    for h in holdings:
        val = valuations.get(h["code"]) or {}
        amount = float(h.get("amount") or 0)
        gszzl = val.get("gszzl")
        today_pnl = round(amount * float(gszzl) / 100, 2) if (gszzl is not None and amount > 0) else None
        rows.append({
            "id": h["id"],
            "code": h["code"],
            "name": val.get("name") or h.get("name") or h["code"],
            "amount": round(amount, 2),
            "gszzl": gszzl,
            "gztime": val.get("gztime"),
            "today_pnl": today_pnl,
            "updated_at": str(h.get("updated_at") or ""),
        })
    return rows


def get_user_detail(user_id: int, now: Optional[datetime] = None) -> Optional[dict]:
    init_db()
    dt = _now_shanghai(now)
    user_rows = _safe_rows(
        "SELECT id, username, created_at FROM users WHERE id=?", (user_id,)
    )
    if not user_rows:
        return None

    overview_list = list_users_overview(now=dt)
    summary = next((u for u in overview_list if u["id"] == user_id), None)

    since_date = (dt - timedelta(days=13)).strftime("%Y-%m-%d")
    daily_rows = _safe_rows(
        "SELECT stat_date, active_seconds, heartbeat_count, last_active_at, last_path "
        "FROM user_activity_daily WHERE user_id=? AND stat_date >= ? ORDER BY stat_date DESC",
        (user_id, since_date),
    )
    daily_activity = [
        {
            "date": r["stat_date"],
            "seconds": int(r["active_seconds"] or 0),
            "heartbeats": int(r["heartbeat_count"] or 0),
            "last_active_at": r["last_active_at"],
            "last_path": r["last_path"],
        }
        for r in daily_rows
    ]

    stock_holdings = _inspect_stock_holdings(user_id)
    fund_holdings = _inspect_fund_holdings(user_id)

    try:
        trades = portfolio.list_trades(user_id, limit=50)
    except sqlite3.OperationalError:
        trades = []

    user_groups = []
    try:
        for g in groups.list_groups(user_id):
            user_groups.append({
                "id": g["id"],
                "name": g["name"],
                "is_reserved": bool(g["is_reserved"]),
                "stocks": groups.list_stocks(user_id, g["id"]),
            })
    except sqlite3.OperationalError:
        user_groups = []

    ai_logs = llm_config.query_usage_logs(user_id=user_id, limit=50)

    return {
        "user": summary or {
            "id": user_id,
            "username": user_rows[0]["username"],
            "created_at": user_rows[0]["created_at"],
        },
        "daily_activity": daily_activity,
        "stock_holdings": stock_holdings,
        "fund_holdings": fund_holdings,
        "trades": trades,
        "groups": user_groups,
        "ai_logs": ai_logs["items"],
        "ai_logs_total": ai_logs["total"],
    }
