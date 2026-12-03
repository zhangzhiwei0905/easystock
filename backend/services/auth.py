"""认证服务 — 用户、多渠道绑定、密码与会话（SQLite 持久化）。"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from typing import Optional

from services import email_otp
from services import portfolio as _portfolio
from services.db import get_conn

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
_MIN_PW_LEN = 6
_TOKEN_TTL = 7 * 24 * 3600


def init_auth_tables() -> None:
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now'))
            )"""
        )
        for col_def in (
            ("display_name", "TEXT"),
            ("avatar_url", "TEXT"),
            ("email", "TEXT"),
            ("phone", "TEXT"),
            ("linuxdo_id", "TEXT"),
            ("linuxdo_username", "TEXT"),
            ("has_password", "INTEGER NOT NULL DEFAULT 1"),
            ("is_admin", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if not _has_column(conn, "users", col_def[0]):
                conn.execute(f"ALTER TABLE users ADD COLUMN {col_def[0]} {col_def[1]}")

        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_phone "
            "ON users(phone) WHERE phone IS NOT NULL AND phone != ''"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email "
            "ON users(email) WHERE email IS NOT NULL AND email != ''"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_linuxdo "
            "ON users(linuxdo_id) WHERE linuxdo_id IS NOT NULL AND linuxdo_id != ''"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                expires_at REAL NOT NULL,
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(user_id) REFERENCES users(id)
            )"""
        )
    email_otp.init_email_otp_table()


def _hash_pw(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", pw.encode(), bytes.fromhex(salt), 100_000
    ).hex()


def _validate(username: str, password: str) -> None:
    if not _USERNAME_RE.match(username or ""):
        raise ValueError("用户名需为 3-20 位字母、数字或下划线")
    if len(password or "") < _MIN_PW_LEN:
        raise ValueError(f"密码至少 {_MIN_PW_LEN} 位")


def mask_phone(phone: Optional[str]) -> str:
    p = (phone or "").strip()
    if len(p) >= 7:
        return f"{p[:3]}****{p[-4:]}"
    return p


def mask_email(email: Optional[str]) -> str:
    e = (email or "").strip()
    if "@" not in e:
        return e
    local, domain = e.split("@", 1)
    if len(local) <= 2:
        return f"{local[:1]}***@{domain}"
    return f"{local[:2]}***@{domain}"


def register(username: str, password: str) -> int:
    _validate(username, password)
    salt = secrets.token_hex(16)
    pw_hash = _hash_pw(password, salt)
    with get_conn() as conn:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE username=?", (username,)
        ).fetchone()
        if exists:
            raise ValueError("用户名已存在")
        cur = conn.execute(
            """INSERT INTO users (username, password_hash, salt, display_name, has_password)
               VALUES (?,?,?,?,1)""",
            (username, pw_hash, salt, username),
        )
        return cur.lastrowid


def verify_credentials(identifier: str, password: str) -> int | None:
    key = (identifier or "").strip()
    if not key or not password:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """SELECT id, password_hash, salt, has_password
               FROM users
               WHERE username=? OR LOWER(email)=LOWER(?) OR phone=?
               LIMIT 1""",
            (key, key, key),
        ).fetchone()
    if not row or not int(row["has_password"] or 0) or not row["salt"]:
        return None
    if hmac.compare_digest(_hash_pw(password, row["salt"]), row["password_hash"]):
        return int(row["id"])
    return None


def get_username(user_id: int) -> str | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT username FROM users WHERE id=?", (user_id,)
        ).fetchone()
    return row["username"] if row else None


def get_user_profile(user_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT id, username, display_name, avatar_url, email, phone,
                      linuxdo_id, linuxdo_username, has_password, is_admin
               FROM users WHERE id=?""",
            (user_id,),
        ).fetchone()
    if not row:
        return None
    username = str(row["username"])
    display_name = str(row["display_name"] or "").strip() or username
    phone = str(row["phone"] or "").strip()
    email = str(row["email"] or "").strip()
    linuxdo_id = str(row["linuxdo_id"] or "").strip()
    linuxdo_username = str(row["linuxdo_username"] or "").strip()
    return {
        "id": int(row["id"]),
        "username": username,
        "display_name": display_name,
        "avatar_url": str(row["avatar_url"] or ""),
        "has_phone": bool(phone),
        "phone_masked": mask_phone(phone) if phone else "",
        "has_email": bool(email),
        "email_masked": mask_email(email) if email else "",
        "has_linuxdo": bool(linuxdo_id),
        "linuxdo_username": linuxdo_username,
        "has_password": bool(int(row["has_password"] or 0)),
        "is_admin": bool(int(row["is_admin"] or 0)),
    }


def is_user_admin(user_id: int | None) -> bool:
    if user_id is None:
        return False
    with get_conn() as conn:
        row = conn.execute("SELECT is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    return bool(row and int(row["is_admin"] or 0) == 1)


def set_user_admin(user_id: int, is_admin: bool) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE users SET is_admin=? WHERE id=?", (1 if is_admin else 0, user_id))


def find_user_by_phone(phone: str) -> dict | None:
    p = (phone or "").strip()
    if not p:
        return None
    with get_conn() as conn:
        row = conn.execute("SELECT id, username, display_name FROM users WHERE phone=?", (p,)).fetchone()
    return dict(row) if row else None


def find_user_by_email(email: str) -> dict | None:
    e = (email or "").strip().lower()
    if not e:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, display_name FROM users WHERE LOWER(email)=?", (e,)
        ).fetchone()
    return dict(row) if row else None


def find_user_by_linuxdo(linuxdo_id: str) -> dict | None:
    lid = str(linuxdo_id or "").strip()
    if not lid:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, display_name FROM users WHERE linuxdo_id=?", (lid,)
        ).fetchone()
    return dict(row) if row else None


def _generate_unique_username(conn, preferred: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_]", "", preferred or "")[:14]
    if len(base) < 3:
        base = f"u_{base}"
    candidate = base
    for _ in range(12):
        exists = conn.execute("SELECT 1 FROM users WHERE username=?", (candidate,)).fetchone()
        if not exists and _USERNAME_RE.match(candidate):
            return candidate
        suffix = secrets.token_hex(2)
        candidate = f"{base[:15]}_{suffix}"[:20]
    return f"u_{secrets.token_hex(5)}"


def find_or_create_phone_user(phone: str, allow_register: bool) -> tuple[int, str, str, bool]:
    p = (phone or "").strip()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, display_name FROM users WHERE phone=?", (p,)
        ).fetchone()
        if row:
            uname = str(row["username"])
            dname = str(row["display_name"] or "").strip() or uname
            return int(row["id"]), uname, dname, False
        if not allow_register:
            raise PermissionError("管理员已关闭新用户注册")
        uname = _generate_unique_username(conn, f"m_{p[-4:]}_{secrets.token_hex(2)}")
        dname = f"股友{p[-4:]}"
        cur = conn.execute(
            """INSERT INTO users (username, password_hash, salt, display_name, phone, has_password)
               VALUES (?, '', '', ?, ?, 0)""",
            (uname, dname, p),
        )
        return int(cur.lastrowid), uname, dname, True


def find_or_create_email_user(email: str, allow_register: bool) -> tuple[int, str, str, bool]:
    e = (email or "").strip().lower()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, display_name FROM users WHERE LOWER(email)=?", (e,)
        ).fetchone()
        if row:
            uname = str(row["username"])
            dname = str(row["display_name"] or "").strip() or uname
            return int(row["id"]), uname, dname, False
        if not allow_register:
            raise PermissionError("管理员已关闭新用户注册")
        local = e.split("@", 1)[0]
        uname = _generate_unique_username(conn, local or "mail")
        dname = local[:24] or uname
        cur = conn.execute(
            """INSERT INTO users (username, password_hash, salt, display_name, email, has_password)
               VALUES (?, '', '', ?, ?, 0)""",
            (uname, dname, e),
        )
        return int(cur.lastrowid), uname, dname, True


def find_or_create_linuxdo_user(
    linuxdo_id: str,
    ld_username: str,
    name: str,
    avatar_url: str,
    allow_register: bool,
) -> tuple[int, str, str, bool]:
    lid = str(linuxdo_id or "").strip()
    clean_ld_username = str(ld_username or "").strip()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, username, display_name FROM users WHERE linuxdo_id=?", (lid,)
        ).fetchone()
        if row:
            uname = str(row["username"])
            dname = str(row["display_name"] or "").strip() or uname
            if avatar_url and clean_ld_username:
                conn.execute(
                    "UPDATE users SET avatar_url=?, linuxdo_username=? WHERE id=?",
                    (avatar_url, clean_ld_username, int(row["id"])),
                )
            elif avatar_url:
                conn.execute(
                    "UPDATE users SET avatar_url=? WHERE id=?",
                    (avatar_url, int(row["id"])),
                )
            elif clean_ld_username:
                conn.execute(
                    "UPDATE users SET linuxdo_username=? WHERE id=?",
                    (clean_ld_username, int(row["id"])),
                )
            return int(row["id"]), uname, dname, False
        if not allow_register:
            raise PermissionError("管理员已关闭新用户注册")
        uname = _generate_unique_username(conn, f"ld_{clean_ld_username}")
        dname = (name or clean_ld_username or uname).strip()[:24]
        cur = conn.execute(
            """INSERT INTO users (username, password_hash, salt, display_name, avatar_url, linuxdo_id, linuxdo_username, has_password)
               VALUES (?, '', '', ?, ?, ?, ?, 0)""",
            (uname, dname, avatar_url, lid, clean_ld_username),
        )
        return int(cur.lastrowid), uname, dname, True


def _table_exists(conn, table: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        is not None
    )


def _merge_user_into_conn(conn, source_uid: int, target_uid: int) -> dict:
    """在同一事务内将 source_uid 的全部业务数据、凭据与权限合并入 target_uid 并删除源账号。"""
    if source_uid == target_uid:
        return {"merged": False, "merged_user_id": None, "merged_username": ""}

    source = conn.execute(
        """SELECT id, username, display_name, avatar_url, email, phone,
                  linuxdo_id, linuxdo_username, is_admin
           FROM users WHERE id=?""",
        (source_uid,),
    ).fetchone()
    target = conn.execute(
        """SELECT id, username, display_name, avatar_url, email, phone,
                  linuxdo_id, linuxdo_username, is_admin
           FROM users WHERE id=?""",
        (target_uid,),
    ).fetchone()
    if not source or not target:
        raise ValueError("账号不存在")

    s_phone = str(source["phone"] or "").strip()
    t_phone = str(target["phone"] or "").strip()
    if t_phone and s_phone and t_phone != s_phone:
        raise ValueError("待合并账号与当前账号已绑定不同手机号/邮箱/Linux.do，无法自动合并")

    s_email = str(source["email"] or "").strip()
    t_email = str(target["email"] or "").strip()
    if t_email and s_email and t_email.lower() != s_email.lower():
        raise ValueError("待合并账号与当前账号已绑定不同手机号/邮箱/Linux.do，无法自动合并")

    s_ld_id = str(source["linuxdo_id"] or "").strip()
    t_ld_id = str(target["linuxdo_id"] or "").strip()
    if t_ld_id and s_ld_id and t_ld_id != s_ld_id:
        raise ValueError("待合并账号与当前账号已绑定不同手机号/邮箱/Linux.do，无法自动合并")

    source_username = str(source["username"] or "")

    if _table_exists(conn, "sessions"):
        conn.execute("UPDATE sessions SET user_id=? WHERE user_id=?", (target_uid, source_uid))

    if _table_exists(conn, "holdings"):
        source_holdings = conn.execute(
            """SELECT id, code, name, cost, shares, pnl_start_date, pnl_start_shares, pnl_start_cash
               FROM holdings WHERE user_id=?""",
            (source_uid,),
        ).fetchall()
        has_trades_table = _table_exists(conn, "portfolio_trades")
        for sh in source_holdings:
            th = conn.execute(
                """SELECT id, code, name, cost, shares, pnl_start_date, pnl_start_shares, pnl_start_cash
                   FROM holdings WHERE user_id=? AND code=? ORDER BY id ASC LIMIT 1""",
                (target_uid, sh["code"]),
            ).fetchone()
            if th:
                t_shares = float(th["shares"] or 0.0)
                s_shares = float(sh["shares"] or 0.0)
                new_shares = t_shares + s_shares
                if new_shares > 0:
                    new_cost = (
                        t_shares * float(th["cost"] or 0.0) + s_shares * float(sh["cost"] or 0.0)
                    ) / new_shares
                else:
                    new_cost = float(th["cost"] or sh["cost"] or 0.0)
                new_start_shares = float(th["pnl_start_shares"] or 0.0) + float(sh["pnl_start_shares"] or 0.0)
                new_start_cash = float(th["pnl_start_cash"] or 0.0) + float(sh["pnl_start_cash"] or 0.0)
                conn.execute(
                    """UPDATE holdings
                       SET cost=?, shares=?, pnl_start_shares=?, pnl_start_cash=?, updated_at=datetime('now')
                       WHERE id=?""",
                    (new_cost, new_shares, new_start_shares, new_start_cash, int(th["id"])),
                )
                if has_trades_table:
                    conn.execute(
                        "UPDATE portfolio_trades SET holding_id=?, user_id=? WHERE holding_id=?",
                        (int(th["id"]), target_uid, int(sh["id"])),
                    )
                conn.execute("DELETE FROM holdings WHERE id=?", (int(sh["id"]),))
            else:
                conn.execute("UPDATE holdings SET user_id=? WHERE id=?", (target_uid, int(sh["id"])))

    if _table_exists(conn, "portfolio_trades"):
        conn.execute("UPDATE portfolio_trades SET user_id=? WHERE user_id=?", (target_uid, source_uid))

    if _table_exists(conn, "fund_holdings"):
        for sf in conn.execute(
            "SELECT id, code, amount FROM fund_holdings WHERE user_id=?",
            (source_uid,),
        ).fetchall():
            tf = conn.execute(
                "SELECT id, amount FROM fund_holdings WHERE user_id=? AND code=?",
                (target_uid, sf["code"]),
            ).fetchone()
            if tf:
                conn.execute(
                    "UPDATE fund_holdings SET amount=?, updated_at=datetime('now') WHERE id=?",
                    (float(tf["amount"] or 0.0) + float(sf["amount"] or 0.0), int(tf["id"])),
                )
                conn.execute("DELETE FROM fund_holdings WHERE id=?", (int(sf["id"]),))
            else:
                conn.execute("UPDATE fund_holdings SET user_id=? WHERE id=?", (target_uid, int(sf["id"])))

    if _table_exists(conn, "groups"):
        has_group_stocks = _table_exists(conn, "group_stocks")
        for sg in conn.execute("SELECT id, name FROM groups WHERE user_id=?", (source_uid,)).fetchall():
            tg = conn.execute(
                "SELECT id FROM groups WHERE user_id=? AND name=?",
                (target_uid, sg["name"]),
            ).fetchone()
            if tg:
                if has_group_stocks:
                    conn.execute(
                        """INSERT OR IGNORE INTO group_stocks (group_id, code, name, added_at)
                           SELECT ?, code, name, added_at FROM group_stocks WHERE group_id=?""",
                        (int(tg["id"]), int(sg["id"])),
                    )
                    conn.execute("DELETE FROM group_stocks WHERE group_id=?", (int(sg["id"]),))
                conn.execute("DELETE FROM groups WHERE id=?", (int(sg["id"]),))
            else:
                conn.execute("UPDATE groups SET user_id=? WHERE id=?", (target_uid, int(sg["id"])))

    if _table_exists(conn, "user_activity_daily"):
        for sa in conn.execute(
            """SELECT stat_date, active_seconds, heartbeat_count, last_active_at, last_path
               FROM user_activity_daily WHERE user_id=?""",
            (source_uid,),
        ).fetchall():
            conn.execute(
                """INSERT INTO user_activity_daily
                   (user_id, stat_date, active_seconds, heartbeat_count, last_active_at, last_path)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(user_id, stat_date) DO UPDATE SET
                     active_seconds = user_activity_daily.active_seconds + excluded.active_seconds,
                     heartbeat_count = user_activity_daily.heartbeat_count + excluded.heartbeat_count,
                     last_path = CASE
                       WHEN excluded.last_active_at >= user_activity_daily.last_active_at
                       THEN excluded.last_path
                       ELSE user_activity_daily.last_path
                     END,
                     last_active_at = CASE
                       WHEN excluded.last_active_at >= user_activity_daily.last_active_at
                       THEN excluded.last_active_at
                       ELSE user_activity_daily.last_active_at
                     END""",
                (
                    target_uid,
                    sa["stat_date"],
                    int(sa["active_seconds"] or 0),
                    int(sa["heartbeat_count"] or 0),
                    sa["last_active_at"],
                    sa["last_path"],
                ),
            )
        conn.execute("DELETE FROM user_activity_daily WHERE user_id=?", (source_uid,))

    if _table_exists(conn, "llm_usage_logs"):
        conn.execute("UPDATE llm_usage_logs SET user_id=? WHERE user_id=?", (target_uid, source_uid))

    for tbl in ("alert_rules", "alert_events", "news_push_events"):
        if _table_exists(conn, tbl):
            conn.execute(f"UPDATE {tbl} SET user_id=? WHERE user_id=?", (target_uid, source_uid))

    for tbl in (
        "watch_analysis",
        "alert_settings",
        "news_push_settings",
        "alert_auction_digests",
        "alert_plan_sources",
        "alert_sync_runs",
        "alert_manual_members",
        "alert_action_acks",
        "alert_plan_mutes",
        "alert_plan_rule_mutes",
        "paper_accounts",
        "paper_positions",
        "paper_trades",
        "paper_decisions",
        "paper_equity_snapshots",
        "paper_cooldowns",
    ):
        if _table_exists(conn, tbl):
            conn.execute(f"UPDATE OR IGNORE {tbl} SET user_id=? WHERE user_id=?", (target_uid, source_uid))
            conn.execute(f"DELETE FROM {tbl} WHERE user_id=?", (source_uid,))

    if _table_exists(conn, "admin_config"):
        conn.execute(
            "UPDATE admin_config SET value=? WHERE key='bark_owner_user_id' AND value=?",
            (str(target_uid), str(source_uid)),
        )

    merged_phone = t_phone or s_phone or None
    merged_email = t_email or s_email or None
    merged_ld_id = t_ld_id or s_ld_id or None
    merged_ld_name = str(target["linuxdo_username"] or "").strip() or str(source["linuxdo_username"] or "").strip()
    merged_avatar = str(target["avatar_url"] or "").strip() or str(source["avatar_url"] or "").strip()
    merged_admin = 1 if (int(target["is_admin"] or 0) or int(source["is_admin"] or 0)) else 0
    merged_display = (
        str(target["display_name"] or "").strip()
        or str(source["display_name"] or "").strip()
        or str(target["username"] or "")
    )

    # 先删除源用户行释放部分唯一索引，再回写合并后的凭据与权限到目标用户
    conn.execute("DELETE FROM users WHERE id=?", (source_uid,))
    conn.execute(
        """UPDATE users
           SET phone=?, email=?, linuxdo_id=?, linuxdo_username=?, avatar_url=?, is_admin=?, display_name=?
           WHERE id=?""",
        (
            merged_phone,
            merged_email,
            merged_ld_id,
            merged_ld_name,
            merged_avatar,
            merged_admin,
            merged_display,
            target_uid,
        ),
    )
    return {"merged": True, "merged_user_id": source_uid, "merged_username": source_username}


def merge_user_into(source_uid: int, target_uid: int) -> dict:
    """将源账号的数据与绑定渠道原子合并入目标账号，供路由或运维脚本调用。"""
    with get_conn() as conn:
        return _merge_user_into_conn(conn, int(source_uid), int(target_uid))


def bind_phone(user_id: int, phone: str) -> dict:
    p = (phone or "").strip()
    with get_conn() as conn:
        other = conn.execute(
            "SELECT id FROM users WHERE phone=? AND id!=?", (p, user_id)
        ).fetchone()
        if other:
            return _merge_user_into_conn(conn, int(other["id"]), user_id)
        conn.execute("UPDATE users SET phone=? WHERE id=?", (p, user_id))
    return {"merged": False, "merged_user_id": None, "merged_username": ""}


def bind_email(user_id: int, email: str) -> dict:
    e = (email or "").strip().lower()
    with get_conn() as conn:
        other = conn.execute(
            "SELECT id FROM users WHERE LOWER(email)=? AND id!=?", (e, user_id)
        ).fetchone()
        if other:
            return _merge_user_into_conn(conn, int(other["id"]), user_id)
        conn.execute("UPDATE users SET email=? WHERE id=?", (e, user_id))
    return {"merged": False, "merged_user_id": None, "merged_username": ""}


def bind_linuxdo(
    user_id: int,
    linuxdo_id: str,
    avatar_url: str = "",
    linuxdo_username: str = "",
) -> dict:
    lid = str(linuxdo_id or "").strip()
    clean_ld_username = str(linuxdo_username or "").strip()
    with get_conn() as conn:
        other = conn.execute(
            "SELECT id FROM users WHERE linuxdo_id=? AND id!=?", (lid, user_id)
        ).fetchone()
        if other:
            res = _merge_user_into_conn(conn, int(other["id"]), user_id)
            if clean_ld_username and avatar_url:
                conn.execute(
                    "UPDATE users SET linuxdo_username=?, avatar_url=COALESCE(NULLIF(avatar_url, ''), ?) WHERE id=?",
                    (clean_ld_username, avatar_url, user_id),
                )
            elif clean_ld_username:
                conn.execute(
                    "UPDATE users SET linuxdo_username=? WHERE id=?",
                    (clean_ld_username, user_id),
                )
            elif avatar_url:
                conn.execute(
                    "UPDATE users SET avatar_url=COALESCE(NULLIF(avatar_url, ''), ?) WHERE id=?",
                    (avatar_url, user_id),
                )
            return res
        if avatar_url and clean_ld_username:
            conn.execute(
                "UPDATE users SET linuxdo_id=?, linuxdo_username=?, avatar_url=COALESCE(NULLIF(avatar_url, ''), ?) WHERE id=?",
                (lid, clean_ld_username, avatar_url, user_id),
            )
        elif clean_ld_username:
            conn.execute(
                "UPDATE users SET linuxdo_id=?, linuxdo_username=? WHERE id=?",
                (lid, clean_ld_username, user_id),
            )
        elif avatar_url:
            conn.execute(
                "UPDATE users SET linuxdo_id=?, avatar_url=COALESCE(NULLIF(avatar_url, ''), ?) WHERE id=?",
                (lid, avatar_url, user_id),
            )
        else:
            conn.execute("UPDATE users SET linuxdo_id=? WHERE id=?", (lid, user_id))
    return {"merged": False, "merged_user_id": None, "merged_username": ""}


def update_display_name(user_id: int, display_name: str) -> str:
    clean = re.sub(r"[\r\n\t]+", " ", (display_name or "").strip())
    if not (1 <= len(clean) <= 24):
        raise ValueError("昵称需为 1-24 个字符")
    with get_conn() as conn:
        conn.execute("UPDATE users SET display_name=? WHERE id=?", (clean, user_id))
    return clean


def set_or_change_password(
    user_id: int, new_password: str, old_password: Optional[str] = None
) -> None:
    if len(new_password or "") < _MIN_PW_LEN:
        raise ValueError(f"新密码至少 {_MIN_PW_LEN} 位")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT password_hash, salt, has_password FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not row:
            raise ValueError("用户不存在")
        if int(row["has_password"] or 0) and row["salt"]:
            if not old_password or not hmac.compare_digest(
                _hash_pw(old_password, row["salt"]), row["password_hash"]
            ):
                raise ValueError("原密码不正确")
        new_salt = secrets.token_hex(16)
        new_hash = _hash_pw(new_password, new_salt)
        conn.execute(
            "UPDATE users SET password_hash=?, salt=?, has_password=1 WHERE id=?",
            (new_hash, new_salt, user_id),
        )


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = time.time() + _TOKEN_TTL
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?,?,?)",
            (token, user_id, expires_at),
        )
    return token


def resolve_token(token: str | None) -> int | None:
    if not token:
        return None
    now = time.time()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, expires_at FROM sessions WHERE token=?", (token,)
        ).fetchone()
        if row is None:
            return None
        if now > row["expires_at"]:
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            return None
        return int(row["user_id"])


def revoke_token(token: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))


def _has_column(conn, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def ensure_user_id_columns() -> None:
    with get_conn() as conn:
        for table in ("holdings", "portfolio_trades"):
            if not _has_column(conn, table, "user_id"):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER")


def migrate_legacy_data(admin_password: str | None) -> None:
    with get_conn() as conn:
        has_users = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    if has_users or not admin_password:
        return
    admin_id = register("admin", admin_password)
    with get_conn() as conn:
        conn.execute(
            "UPDATE holdings SET user_id=? WHERE user_id IS NULL", (admin_id,)
        )
        conn.execute(
            "UPDATE portfolio_trades SET user_id=? WHERE user_id IS NULL", (admin_id,)
        )


def init_all(admin_password: str | None) -> None:
    """统一启动初始化：建持仓/认证表 → 加 user_id 列 → 迁移历史数据 → 合并重复持仓。"""
    _portfolio.init_db()
    init_auth_tables()
    ensure_user_id_columns()
    migrate_legacy_data(admin_password)
    _portfolio.dedupe_holdings()
