"""独立模拟操盘账户：成交、T+1、风控线与 API。"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from services import alerts, db, paper_trading as paper

SH = ZoneInfo("Asia/Shanghai")
DAY1 = "2026-11-04"
DAY2 = "2026-11-05"
DAY3 = "2026-11-06"
DAY4 = "2026-11-09"
DAY5 = "2026-11-10"


def _at(day: str = DAY1, hhmm: str = "10:00:00") -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}").replace(tzinfo=SH)


def _add_stop_rule(
    code: str = "000001",
    *,
    day: str = DAY1,
    level: float = 9.5,
    name: str = "平安银行",
) -> None:
    alerts.init_db()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, trade_date,
                   status, created_at)
               VALUES (1, ?, ?, 'journal', 's2', 'break_below', ?,
                       0.0025, 'tick', 1, 1, ?, 'armed', ?)""",
            (code, name, level, day, _at(day).isoformat()),
        )


def _buy_signal(
    event_id: int,
    *,
    day: str = DAY1,
    code: str = "000001",
    name: str = "平安银行",
    line: str = "s1",
    level: float = 10.0,
    trigger: float = 10.05,
    action_kind: str = "open",
    stop: float | None = None,
) -> dict:
    if stop is not None:
        _add_stop_rule(code, day=day, level=stop, name=name)
    return paper.on_alert_event(
        user_id=1,
        trade_date=day,
        code=code,
        name=name,
        line=line,
        direction="touch",
        role="journal",
        action_kind=action_kind,
        price_level=level,
        trigger_price=trigger,
        event_id=event_id,
        rule_id=event_id,
        now=_at(day),
        quote={"price": trigger},
    )


def _stop_signal(
    event_id: int,
    *,
    day: str = DAY3,
    code: str = "000001",
    name: str = "平安银行",
    level: float = 9.5,
    trigger: float = 9.4,
) -> dict:
    return paper.on_alert_event(
        user_id=1,
        trade_date=day,
        code=code,
        name=name,
        line="s2",
        direction="break_below",
        role="journal",
        action_kind="avoid",
        price_level=level,
        trigger_price=trigger,
        event_id=event_id,
        rule_id=event_id,
        now=_at(day),
        quote={"price": trigger},
    )


def _position(code: str = "000001") -> dict:
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM paper_positions WHERE user_id=1 AND code=?",
            (code,),
        ).fetchone()
    return dict(row) if row else {}


def test_first_buy_uses_target_price_and_records_idempotently():
    result = _buy_signal(1, stop=9.5)

    assert result["status"] == "traded"
    account = paper.ensure_account(1, now=_at())
    assert account["cash"] == pytest.approx(79_995.0)
    position = _position()
    assert position["shares"] == 2000
    assert position["avg_cost"] == pytest.approx(10.0025)
    assert position["last_price"] == 10.0

    trades = paper.list_trades(1)
    assert len(trades) == 1
    trade = trades[0]
    assert trade["action"] == "open"
    assert trade["action_label"] == "建仓"
    assert trade["trigger_price"] == 10.05
    assert trade["fill_price"] == 10.0
    assert trade["shares"] == 2000
    assert trade["fee"] == 5.0
    assert trade["cash_after"] == 79_995.0

    assert _buy_signal(1)["status"] == "duplicate"
    assert len(paper.list_trades(1)) == 1


def test_add_is_capped_at_thirty_percent_then_stop_sells_everything():
    _buy_signal(1, trigger=10.05, stop=9.5)
    added = _buy_signal(
        2, day=DAY2, level=10.2, trigger=10.2, action_kind="add")

    assert added["status"] == "traded"
    position = _position()
    assert position["shares"] == 2900
    same_day = _buy_signal(
        3, day=DAY2, level=10.3, trigger=10.3, action_kind="add")
    assert same_day["status"] == "skip"
    assert same_day["decision"]["reason_code"] == "skip_add_limit"
    at_cap = _buy_signal(
        4, day=DAY3, level=10.5, trigger=10.5, action_kind="add")
    assert at_cap["status"] == "skip"
    assert at_cap["decision"]["reason_code"] == "skip_max_weight"

    sold = _stop_signal(5, day=DAY4)
    assert sold["status"] == "traded"
    assert not _position()
    trades = paper.list_trades(1)
    assert [trade["action"] for trade in trades[:2]] == ["sell", "add"]
    last = trades[0]
    assert last["shares"] == 2900
    assert last["trigger_price"] == 9.4
    assert last["fill_price"] == 9.4
    assert last["realized_pnl"] < 0


def test_buy_point_is_not_a_buy_when_no_position_and_stop_breaks():
    result = _stop_signal(10, day=DAY1, trigger=9.9)

    assert result["status"] == "skip"
    assert result["decision"]["reason_code"] == "skip_avoid"
    assert paper.list_trades(1) == []
    decisions = paper.list_decisions(1)
    assert decisions[0]["action_label"] == "今天别碰"


def test_same_day_stop_is_t1_locked_and_unlocks_next_day():
    _buy_signal(20, trigger=10.0, stop=9.5)

    first = paper.evaluate_positions(
        DAY1, {"000001": {"price": 9.4}}, now=_at(DAY1, "14:00:00"))
    assert first == 1
    assert _position()["shares"] == 2000
    decisions = paper.list_decisions(1)
    assert {row["reason_code"] for row in decisions} >= {
        "skip_t1", "skip_avoid",
    }

    blocked = _buy_signal(21, day=DAY1, trigger=10.0, stop=9.5)
    assert blocked["status"] == "skip"
    assert blocked["decision"]["reason_code"] == "skip_avoid"

    paper.evaluate_positions(
        DAY2, {"000001": {"price": 9.4}}, now=_at(DAY2, "10:00:00"))
    assert not _position()
    assert paper.list_trades(1)[0]["action"] == "sell"


def test_reduce_line_sells_once_per_wave_until_reclaimed():
    _buy_signal(30, trigger=10.0, stop=9.5)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE paper_positions SET stop_price=9.0, reduce_price=9.8 "
            "WHERE user_id=1")

    paper.evaluate_positions(
        DAY2, {"000001": {"price": 9.7}}, now=_at(DAY2, "10:00:00"))
    assert _position()["shares"] == 1000
    trade = paper.list_trades(1)[0]
    assert trade["action"] == "reduce" and trade["shares"] == 1000

    paper.evaluate_positions(
        DAY2, {"000001": {"price": 9.6}}, now=_at(DAY2, "10:05:00"))
    assert _position()["shares"] == 1000

    paper.evaluate_positions(
        DAY2, {"000001": {"price": 9.9}}, now=_at(DAY2, "10:10:00"))
    assert _position()["reduce_done"] == 1
    paper.evaluate_positions(
        DAY2, {"000001": {"price": 9.7}}, now=_at(DAY2, "10:15:00"))
    assert _position()["shares"] == 1000

    paper.evaluate_positions(
        DAY3, {"000001": {"price": 9.9}}, now=_at(DAY3, "10:00:00"))
    assert _position()["shares"] == 1000
    assert _position()["reduce_done"] == 0

    paper.evaluate_positions(
        DAY4, {"000001": {"price": 9.7}}, now=_at(DAY4, "10:00:00"))
    assert _position()["shares"] == 500
    trades = paper.list_trades(1)
    assert [trade["shares"] for trade in trades[:2]] == [500, 1000]


def test_max_positions_blocks_the_sixth_stock():
    for index, code in enumerate(
            ("000001", "000002", "000003", "000004", "000005"), start=40):
        assert _buy_signal(
            index, code=code, name=f"股票{code}", trigger=10.0, stop=9.5,
        )["status"] == "traded"

    blocked = _buy_signal(
        50, code="000006", name="股票000006", trigger=10.0)
    assert blocked["status"] == "skip"
    assert blocked["decision"]["reason_code"] == "skip_max_positions"


def test_daily_level_refresh_and_snapshot():
    _buy_signal(60, trigger=10.0, stop=9.5)

    def levels(code, now=None):
        return {
            "ok": True,
            "code": code,
            "s1": 9.7,
            "s2": 9.5,
            "ma5": 9.8,
            "buy_zone": [9.7, 10.2],
        }

    assert paper.refresh_position_levels(
        DAY2, now=_at(DAY2, "08:56:00"), levels_fn=levels) == 1
    position = _position()
    assert position["stop_price"] == 9.5
    assert position["reduce_price"] == 9.8
    assert position["buy_low"] == 9.7
    assert position["buy_high"] == 10.2

    paper.capture_all_snapshots(
        DAY2, {"000001": {"price": 10.1}}, now=_at(DAY2, "14:59:00"))
    history = paper.equity_history(1)
    assert history[-1]["trade_date"] == DAY2
    assert history[-1]["equity"] == pytest.approx(100_195.0)


def test_engine_fire_does_not_create_paper_trade():
    alerts.init_db()
    paper.init_db()
    now = _at(DAY1, "10:10:00")
    _add_stop_rule(level=9.5, day=DAY1)
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, trade_date,
                   status, created_at)
               VALUES (1, '000001', '平安银行', 'journal', 's1', 'touch',
                       10.0, 0.0025, 'minute', 1, 2, ?, 'armed', ?)""",
            (DAY1, now.isoformat()),
        )
        rule_id = int(cur.lastrowid)
        row = conn.execute(
            f"SELECT {alerts._RULE_COLUMNS} FROM alert_rules WHERE id=?",
            (rule_id,),
        ).fetchone()
    rule = dict(row)
    engine = alerts.MonitorEngine(now_fn=lambda: now)
    engine._fire(rule, 10.02, now, {"price": 10.02})

    assert len(alerts.get_events(DAY1)) == 1
    assert paper.list_trades(1) == []


def test_buy_requires_a_stop_line_and_a_two_percent_cushion():
    no_stop = _buy_signal(70)
    assert no_stop["status"] == "skip"
    assert no_stop["decision"]["reason_code"] == "skip_no_stop"
    assert paper.list_trades(1) == []

    too_close = _buy_signal(71, stop=9.9)
    assert too_close["status"] == "skip"
    assert too_close["decision"]["reason_code"] == "skip_stop_too_close"

    below_stop = _buy_signal(72, stop=10.2)
    assert below_stop["status"] == "skip"
    assert below_stop["decision"]["reason_code"] == "skip_below_stop"
    assert paper.list_trades(1) == []


def test_stop_loss_enters_cooldown_and_resumes_after_one_full_day():
    _buy_signal(80, day=DAY1, trigger=10.0, stop=9.5)
    sold = _stop_signal(81, day=DAY2, level=9.5, trigger=9.4)
    assert sold["status"] == "traded"
    assert not _position()

    blocked = _buy_signal(82, day=DAY3, trigger=10.0, stop=9.5)
    assert blocked["status"] == "skip"
    assert blocked["decision"]["reason_code"] == "skip_cooldown"
    assert "11-09" in blocked["decision"]["reason"]

    resumed = _buy_signal(83, day=DAY4, trigger=10.0, stop=9.5)
    assert resumed["status"] == "traded"
    assert len(paper.list_trades(1)) == 3


def test_stop_day_blocks_a_same_day_rebuy():
    _buy_signal(90, day=DAY1, trigger=10.0, stop=9.5)
    _stop_signal(91, day=DAY2, level=9.5, trigger=9.4)

    rebuy = _buy_signal(92, day=DAY2, trigger=10.0, stop=9.5)
    assert rebuy["status"] == "skip"
    assert rebuy["decision"]["reason_code"] == "skip_avoid"
    assert len(paper.list_trades(1)) == 2


def test_stop_event_locked_by_t1_also_blocks_a_same_day_rebuy():
    _buy_signal(93, day=DAY1, trigger=10.0, stop=9.5)

    stopped = _stop_signal(94, day=DAY1, level=9.5, trigger=9.4)
    assert stopped["status"] == "skip"
    assert stopped["decision"]["reason_code"] == "skip_t1"

    rebuy = _buy_signal(95, day=DAY1, trigger=10.0, stop=9.5)
    assert rebuy["status"] == "skip"
    assert rebuy["decision"]["reason_code"] == "skip_avoid"
    assert len(paper.list_trades(1)) == 1


def test_losing_add_needs_three_percent_discount_and_is_only_allowed_once():
    _buy_signal(100, day=DAY1, trigger=10.0, stop=9.0)

    too_shallow = _buy_signal(
        101, day=DAY2, level=9.8, trigger=9.8, action_kind="add")
    assert too_shallow["status"] == "skip"
    assert too_shallow["decision"]["reason_code"] == "skip_add_losing"

    rescue = _buy_signal(
        102, day=DAY2, level=9.6, trigger=9.6, action_kind="add")
    assert rescue["status"] == "traded"
    position = _position()
    assert position["shares"] == 3000
    assert position["rescue_add_done"] == 1

    again = _buy_signal(
        103, day=DAY3, level=9.5, trigger=9.5, action_kind="add")
    assert again["status"] == "skip"
    assert again["decision"]["reason_code"] == "skip_add_losing"
    assert "亏损补仓" in paper.list_trades(1)[0]["reason"]


def test_one_buy_per_stock_per_day():
    first = _buy_signal(110, day=DAY1, trigger=10.0, stop=9.5)
    assert first["status"] == "traded"

    second = _buy_signal(
        111, day=DAY1, level=10.1, trigger=10.1, action_kind="add")
    assert second["status"] == "skip"
    assert second["decision"]["reason_code"] == "skip_add_limit"
    assert len(paper.list_trades(1)) == 1


def test_breakeven_line_and_twenty_percent_take_profit():
    _buy_signal(120, day=DAY1, trigger=10.0, stop=9.0)

    paper.evaluate_positions(
        DAY2, {"000001": {"price": 12.1}}, now=_at(DAY2, "10:00:00"))
    position = _position()
    assert position["shares"] == 1000
    assert position["breakeven_active"] == 1
    assert position["take_profit_done"] == 1
    assert position["reduce_done"] == 0

    rows = paper.list_positions(1, trade_date=DAY2, now=_at(DAY2))
    assert rows[0]["effective_stop"] == pytest.approx(10.0025)
    trade = paper.list_trades(1)[0]
    assert trade["reason_code"] == "take_profit"
    assert trade["shares"] == 1000

    paper.evaluate_positions(
        DAY3, {"000001": {"price": 9.9}}, now=_at(DAY3, "10:00:00"))
    assert not _position()
    trade = paper.list_trades(1)[0]
    assert trade["reason_code"] == "breakeven_stop"
    assert trade["shares"] == 1000


def test_add_must_stay_two_percent_above_the_breakeven_line():
    _buy_signal(125, day=DAY1, trigger=10.0, stop=9.0)
    paper.evaluate_positions(
        DAY2, {"000001": {"price": 11.5}}, now=_at(DAY2, "10:00:00"))
    assert _position()["breakeven_active"] == 1

    add = _buy_signal(
        126, day=DAY3, level=10.1, trigger=10.1, action_kind="add")
    assert add["status"] == "skip"
    assert add["decision"]["reason_code"] == "skip_stop_too_close"


def test_cash_reserve_blocks_a_new_position():
    paper.init_db()
    paper.ensure_account(1, now=_at(DAY1))
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE paper_accounts SET cash=10000 WHERE user_id=1")
        for code in ("000001", "000002", "000003"):
            conn.execute(
                """INSERT INTO paper_positions (
                       user_id, code, name, shares, avg_cost, last_price,
                       last_price_date, stop_price, opened_at, updated_at)
                   VALUES (1, ?, ?, 3000, 10.0, 10.0, ?, 9.0, ?, ?)""",
                (code, f"股票{code}", DAY1, f"{DAY1}T10:00:00",
                 f"{DAY1}T10:00:00"),
            )

    result = _buy_signal(
        130, code="000004", name="股票000004", trigger=10.0, stop=9.5)
    assert result["status"] == "skip"
    assert result["decision"]["reason_code"] == "skip_cash_reserve"


def test_init_db_adds_v2_position_columns_to_an_old_database():
    with db.get_conn() as conn:
        conn.execute(
            """CREATE TABLE paper_positions (
                   user_id INTEGER NOT NULL,
                   code TEXT NOT NULL,
                   name TEXT NOT NULL,
                   shares INTEGER NOT NULL,
                   avg_cost REAL NOT NULL,
                   last_price REAL,
                   last_price_date TEXT,
                   stop_price REAL,
                   reduce_price REAL,
                   buy_low REAL,
                   buy_high REAL,
                   levels_updated_on TEXT,
                   opened_at TEXT NOT NULL,
                   updated_at TEXT NOT NULL,
                   PRIMARY KEY(user_id, code)
               )"""
        )

    paper.init_db()
    with db.get_conn() as conn:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(paper_positions)")
        }
    assert {
        "reduce_done", "breakeven_active", "take_profit_done",
        "rescue_add_done",
    } <= columns


def test_daily_refresh_keeps_existing_stop_when_new_levels_are_missing():
    _buy_signal(140, day=DAY1, trigger=10.0, stop=9.5)

    def levels(code, now=None):
        return {"ok": True, "code": code, "ma5": 9.8}

    assert paper.refresh_position_levels(
        DAY2, now=_at(DAY2, "08:56:00"), levels_fn=levels) == 1
    position = _position()
    assert position["stop_price"] == pytest.approx(9.5)
    assert position["reduce_price"] == pytest.approx(9.8)


def test_daily_refresh_never_lowers_an_existing_stop():
    _buy_signal(141, day=DAY1, trigger=10.0, stop=9.8)

    def levels(code, now=None):
        return {
            "ok": True,
            "code": code,
            "s2": 9.5,
            "ma5": 9.9,
        }

    assert paper.refresh_position_levels(
        DAY2, now=_at(DAY2, "08:56:00"), levels_fn=levels) == 1
    position = _position()
    assert position["stop_price"] == pytest.approx(9.8)
    assert position["reduce_price"] == pytest.approx(9.9)


def test_paper_routes_retired():
    import main

    with TestClient(main.app) as client:
        assert client.get("/api/paper").status_code == 404
        assert client.get("/api/paper/notifications").status_code == 404
        assert client.post("/api/paper/reset", json={"confirm": True}).status_code == 404


def test_notifications_cover_trades_not_skips_and_ack_is_monotonic():
    _buy_signal(200, day=DAY1, code="000001", name="平安银行", trigger=10.0, stop=9.5)
    # 同一天重复买入会被记为 skip_add_limit，不应进入通知
    skipped = _buy_signal(201, day=DAY1, code="000001", name="平安银行", trigger=10.0, stop=9.5)
    assert skipped["status"] == "skip"
    # 建仓第二只用于后续测试保本/止盈/减仓
    _buy_signal(202, day=DAY1, code="000002", name="万科A", trigger=10.0, stop=9.5)

    # DAY2 触发 20% 止盈 + 保本卖出
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE paper_positions SET reduce_price=10.5 WHERE user_id=1 AND code='000001'"
        )
        conn.execute(
            "UPDATE paper_positions SET breakeven_active=1 WHERE user_id=1 AND code='000002'"
        )
    # 000001 涨到 12.1（20%止盈）；000002 跌破成本 10.0 触发保本卖出
    paper.evaluate_positions(
        DAY2,
        {"000001": {"price": 12.1}, "000002": {"price": 9.95}},
        now=_at(DAY2, "10:15:00"),
    )
    # DAY3 000001 跌破减仓线 10.5（仍高于成本 10.0025 保本线）触发破线减仓
    paper.evaluate_positions(
        DAY3,
        {"000001": {"price": 10.4}},
        now=_at(DAY3, "10:20:00"),
    )

    snap = paper.get_notifications(1, trade_date=DAY3, now=_at(DAY3, "10:25:00"))
    # 共 5 笔成交：DAY1 两笔建仓，DAY2 止盈 + 保本卖出，DAY3 破线减仓；skip_add_limit 不在其中
    assert snap["unread_count"] == 5
    assert snap["today_count"] == 1
    assert [t["reason_code"] for t in snap["today_trades"]] == ["reduce_break"]
    assert {t["reason_code"] for t in snap["unread_trades"]} == {
        "entry_s1", "take_profit", "breakeven_stop", "reduce_break",
    }

    # 部分已读：确认到第 3 笔，剩余 2 笔未读
    third_id = snap["unread_trades"][2]["id"]
    after_partial = paper.ack_notifications(1, up_to_id=third_id, now=_at(DAY3, "10:26:00"))
    assert after_partial["last_seen_trade_id"] == third_id
    assert after_partial["unread_count"] == 2
    assert after_partial["today_count"] == 1

    # 乱序小 ID 不能把游标往回推
    after_stale = paper.ack_notifications(1, up_to_id=1, now=_at(DAY3, "10:26:30"))
    assert after_stale["last_seen_trade_id"] == third_id
    assert after_stale["unread_count"] == 2

    # 全量已读：unread_count 清零，但当日 today_trades 仍保留作全天参考
    after_full = paper.ack_notifications(1, now=_at(DAY3, "10:27:00"))
    assert after_full["unread_count"] == 0
    assert after_full["unread_trades"] == []
    assert after_full["today_count"] == 1
    assert len(after_full["today_trades"]) == 1


def test_notifications_migration_backfills_only_past_trades(monkeypatch):
    # 先用旧表结构模拟历史升级库（paper_accounts 不含 last_seen_trade_id）
    with db.get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE paper_accounts (
              user_id INTEGER PRIMARY KEY,
              initial_cash REAL NOT NULL,
              cash REAL NOT NULL,
              started_on TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE paper_positions (
              user_id INTEGER NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              shares INTEGER NOT NULL,
              avg_cost REAL NOT NULL,
              last_price REAL,
              last_price_date TEXT,
              stop_price REAL,
              reduce_price REAL,
              buy_low REAL,
              buy_high REAL,
              levels_updated_on TEXT,
              opened_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY(user_id, code)
            );
            CREATE TABLE paper_trades (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              ts TEXT NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              action TEXT NOT NULL CHECK(action IN ('open','add','reduce','sell')),
              reason_code TEXT NOT NULL,
              reason TEXT NOT NULL,
              signal_key TEXT NOT NULL,
              event_id INTEGER,
              rule_id INTEGER,
              line TEXT,
              direction TEXT,
              trigger_price REAL NOT NULL,
              fill_price REAL NOT NULL,
              shares INTEGER NOT NULL,
              amount REAL NOT NULL,
              fee REAL NOT NULL,
              cash_after REAL NOT NULL,
              position_after INTEGER NOT NULL,
              avg_cost_after REAL NOT NULL,
              realized_pnl REAL NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              UNIQUE(user_id, signal_key)
            );
            INSERT INTO paper_accounts (user_id, initial_cash, cash, started_on, created_at, updated_at)
            VALUES (1, 100000, 60000, '2026-11-04', '2026-11-04T09:30:00+08:00', '2026-11-04T09:30:00+08:00');
            INSERT INTO paper_trades (
              id, user_id, trade_date, ts, code, name, action, reason_code, reason,
              signal_key, trigger_price, fill_price, shares, amount, fee,
              cash_after, position_after, avg_cost_after, realized_pnl, created_at
            ) VALUES
            (10, 1, '2026-11-04', '2026-11-04T10:00:00+08:00', '000001', '平安银行', 'open', 'entry_s1', '旧日建仓',
             'evt:10', 10.0, 10.0, 2000, 20000, 5.0, 80000, 2000, 10.0025, 0, '2026-11-04T10:00:00+08:00'),
            (11, 1, '2026-11-05', '2026-11-05T10:05:00+08:00', '000002', '万科A', 'open', 'entry_s1', '今日建仓',
             'evt:11', 10.0, 10.0, 2000, 20000, 5.0, 60000, 2000, 10.0025, 0, '2026-11-05T10:05:00+08:00');
            """
        )
    monkeypatch.setattr(paper, "business_date", lambda now=None: DAY2)
    snap = paper.get_notifications(1, trade_date=DAY2)
    assert snap["last_seen_trade_id"] == 10
    assert snap["unread_count"] == 1
    assert [t["id"] for t in snap["unread_trades"]] == [11]
    assert snap["today_count"] == 1


def test_paper_notification_service_ack_and_reset():
    from services import auth as auth_service

    auth_service.init_auth_tables()
    user_id = auth_service.register("notifuser", "secret1")
    _add_stop_rule("000001", day=DAY1, level=9.5)
    with db.get_conn() as conn:
        conn.execute("UPDATE alert_rules SET user_id=? WHERE user_id=1", (user_id,))
    res = paper.on_alert_event(
        user_id=user_id,
        trade_date=DAY1,
        code="000001",
        name="平安银行",
        line="s1",
        direction="touch",
        role="journal",
        action_kind="open",
        price_level=10.0,
        trigger_price=10.02,
        event_id=901,
        rule_id=901,
        now=_at(DAY1),
        quote={"price": 10.02},
    )
    assert res["status"] == "traded"

    body = paper.get_notifications(user_id, trade_date=DAY1)
    assert body["unread_count"] == 1
    assert body["today_count"] == 1

    acked = paper.ack_notifications(user_id)
    assert acked["unread_count"] == 0

    paper.reset_account(user_id)
    after_reset = paper.get_notifications(user_id, trade_date=DAY1)
    assert after_reset["last_seen_trade_id"] == 0
    assert after_reset["unread_count"] == 0
    assert after_reset["today_count"] == 0
