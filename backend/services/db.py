"""统一的 SQLite 连接入口。DB_PATH 为模块级变量，测试可覆盖。"""
from __future__ import annotations

import sqlite3

from config import DB_PATH as _DEFAULT_DB_PATH

DB_PATH = _DEFAULT_DB_PATH


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn
