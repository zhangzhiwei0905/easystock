"""自定义分组服务 — SQLite CRUD（按 user_id 隔离，模式照抄 services/portfolio.py）。"""
from __future__ import annotations

import sqlite3

from services.db import get_conn as _conn

RESERVED_GROUP_NAME = "明日关注"


def init_db() -> None:
    with _conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                is_reserved INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, name)
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS group_stocks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                added_at TEXT DEFAULT (datetime('now')),
                UNIQUE(group_id, code),
                FOREIGN KEY(group_id) REFERENCES groups(id)
            )"""
        )


def list_groups(user_id: int) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT g.id, g.name, g.is_reserved, "
            "(SELECT COUNT(*) FROM group_stocks WHERE group_id=g.id) AS stock_count "
            "FROM groups g WHERE g.user_id=? ORDER BY g.is_reserved DESC, g.id",
            (user_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def create_group(user_id: int, name: str) -> int:
    name = name.strip()
    if not name:
        raise ValueError("分组名不能为空")
    with _conn() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO groups (user_id, name) VALUES (?,?)", (user_id, name))
        except sqlite3.IntegrityError:
            raise ValueError("分组名已存在")
        return cur.lastrowid


def _get_group(conn: sqlite3.Connection, user_id: int, gid: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, name, is_reserved FROM groups WHERE id=? AND user_id=?",
        (gid, user_id)).fetchone()


def rename_group(user_id: int, gid: int, name: str) -> None:
    name = name.strip()
    if not name:
        raise ValueError("分组名不能为空")
    with _conn() as conn:
        g = _get_group(conn, user_id, gid)
        if not g:
            raise LookupError("分组不存在")
        try:
            conn.execute("UPDATE groups SET name=? WHERE id=?", (name, gid))
        except sqlite3.IntegrityError:
            raise ValueError("分组名已存在")


def delete_group(user_id: int, gid: int) -> None:
    with _conn() as conn:
        g = _get_group(conn, user_id, gid)
        if not g:
            raise LookupError("分组不存在")
        conn.execute("DELETE FROM group_stocks WHERE group_id=?", (gid,))
        conn.execute("DELETE FROM groups WHERE id=?", (gid,))


def ensure_reserved_group(user_id: int) -> int:
    with _conn() as conn:
        row = conn.execute(
            "SELECT id FROM groups WHERE user_id=? AND is_reserved=1", (user_id,)
        ).fetchone()
        if row:
            return row["id"]
        try:
            cur = conn.execute(
                "INSERT INTO groups (user_id, name, is_reserved) VALUES (?,?,1)",
                (user_id, RESERVED_GROUP_NAME))
            return cur.lastrowid
        except sqlite3.IntegrityError:
            # Concurrent insert from another request; fetch and return the existing id
            row = conn.execute(
                "SELECT id FROM groups WHERE user_id=? AND is_reserved=1", (user_id,)
            ).fetchone()
            return row["id"]


def list_stocks(user_id: int, gid: int) -> list[dict]:
    with _conn() as conn:
        if not _get_group(conn, user_id, gid):
            raise LookupError("分组不存在")
        rows = conn.execute(
            "SELECT code, name FROM group_stocks WHERE group_id=? ORDER BY id",
            (gid,)).fetchall()
    return [dict(r) for r in rows]


def add_stock(user_id: int, gid: int, code: str, name: str) -> None:
    with _conn() as conn:
        if not _get_group(conn, user_id, gid):
            raise LookupError("分组不存在")
        conn.execute(
            "INSERT OR IGNORE INTO group_stocks (group_id, code, name) VALUES (?,?,?)",
            (gid, code, name))


def remove_stock(user_id: int, gid: int, code: str) -> None:
    with _conn() as conn:
        if not _get_group(conn, user_id, gid):
            raise LookupError("分组不存在")
        conn.execute(
            "DELETE FROM group_stocks WHERE group_id=? AND code=?", (gid, code))


def membership(user_id: int, code: str) -> list[int]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT g.id FROM groups g JOIN group_stocks gs ON gs.group_id = g.id "
            "WHERE g.user_id=? AND gs.code=?", (user_id, code)).fetchall()
    return [r["id"] for r in rows]
