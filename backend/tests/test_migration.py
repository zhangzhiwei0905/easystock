from services import auth, db, portfolio


def _setup_tables():
    portfolio.init_db()       # 建 holdings / portfolio_trades
    auth.init_auth_tables()   # 建 users / sessions
    auth.ensure_user_id_columns()


def _insert_legacy_holding():
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (code, name, cost, shares) VALUES (?,?,?,?)",
            ("sh600000", "浦发银行", 10.0, 100),
        )


def test_ensure_columns_idempotent():
    portfolio.init_db()
    auth.ensure_user_id_columns()
    auth.ensure_user_id_columns()  # 第二次不应报错
    cols = [r["name"] for r in db.get_conn().execute("PRAGMA table_info(holdings)")]
    assert "user_id" in cols


def test_portfolio_snapshot_columns_preserve_legacy_holding():
    with db.get_conn() as conn:
        conn.execute(
            """CREATE TABLE holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                name TEXT,
                cost REAL NOT NULL,
                shares REAL NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now'))
            )"""
        )
        conn.execute(
            "INSERT INTO holdings (code, name, cost, shares) VALUES (?,?,?,?)",
            ("002458", "益生股份", 10.995, 1000),
        )

    portfolio.init_db()

    with db.get_conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(holdings)")}
        row = conn.execute(
            "SELECT pnl_start_date, pnl_start_shares, pnl_start_cash "
            "FROM holdings WHERE code='002458'"
        ).fetchone()
    assert {"pnl_start_date", "pnl_start_shares", "pnl_start_cash"} <= cols
    assert row["pnl_start_date"] is None
    assert row["pnl_start_shares"] == 0
    assert row["pnl_start_cash"] == 0


def test_migration_assigns_legacy_rows_to_admin():
    _setup_tables()
    _insert_legacy_holding()
    auth.migrate_legacy_data("admin-pass-123")
    admin_id = auth.verify_credentials("admin", "admin-pass-123")
    assert admin_id is not None
    with db.get_conn() as conn:
        row = conn.execute("SELECT user_id FROM holdings WHERE code=?", ("sh600000",)).fetchone()
    assert row["user_id"] == admin_id


def test_migration_idempotent():
    _setup_tables()
    _insert_legacy_holding()
    auth.migrate_legacy_data("admin-pass-123")
    auth.migrate_legacy_data("admin-pass-123")  # 二次不应再建用户或报错
    with db.get_conn() as conn:
        n = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    assert n == 1


def test_no_admin_password_skips_seeding():
    _setup_tables()
    auth.migrate_legacy_data(None)
    with db.get_conn() as conn:
        n = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    assert n == 0
