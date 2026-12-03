"""明日关注 AI 分析结果持久化 — 按 user_id+code 存最新一次分析（覆盖式，不留历史版本）。"""
from __future__ import annotations

from services.db import get_conn as _conn


def init_db() -> None:
    with _conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS watch_analysis (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                facts TEXT,
                analysis TEXT,
                generated_at TEXT DEFAULT (datetime('now')),
                UNIQUE(user_id, code)
            )"""
        )


def get_analysis(user_id: int, code: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute(
            "SELECT code, analysis, generated_at FROM watch_analysis "
            "WHERE user_id=? AND code=?", (user_id, code)).fetchone()
    return dict(row) if row else None


def save_analysis(user_id: int, code: str, facts: str, analysis: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO watch_analysis (user_id, code, facts, analysis, generated_at) "
            "VALUES (?,?,?,?,datetime('now')) "
            "ON CONFLICT(user_id, code) DO UPDATE SET "
            "facts=excluded.facts, analysis=excluded.analysis, generated_at=excluded.generated_at",
            (user_id, code, facts, analysis))


def get_all_for_user(user_id: int) -> dict[str, dict]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT code, analysis, generated_at FROM watch_analysis WHERE user_id=?",
            (user_id,)).fetchall()
    return {r["code"]: dict(r) for r in rows}
