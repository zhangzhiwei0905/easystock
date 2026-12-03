"""持仓自动纳入盯盘：新增、移除、失败保留、journal 去重与用户隔离。"""
from __future__ import annotations

from services import alerts, db, portfolio

DAY = "2026-11-10"


def _init_holdings() -> None:
    portfolio.init_db()
    with db.get_conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(holdings)")}
        if "user_id" not in cols:
            conn.execute("ALTER TABLE holdings ADD COLUMN user_id INTEGER")


def _add_holding(user_id: int, code: str, name: str, shares: float = 100) -> None:
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares) VALUES (?,?,?,?,?)",
            (user_id, code, name, 10.0, shares))


def _suggest_ok(code: str, **_):
    base = 10.0 if code == "000001" else 20.0
    return {
        "ok": True,
        "code": code,
        "s1": base,
        "s2": base - 0.3,
        "ma5": base - 0.5,
        "buy_zone": [base - 0.2, base * 0.98],
    }


def test_holding_sync_creates_plain_rules_and_is_idempotent(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)

    out = alerts.sync_holding_rules(DAY, user_id=1)
    assert out["inserted"] == 5 and out["failed"] == 0

    rules = alerts.get_rules(DAY, user_id=1)
    assert {r["source"] for r in rules} == {"holding"}
    assert {r["line"] for r in rules} == {"s1", "s2", "ma5", "buy_zone"}
    assert all("持仓自动同步" in (r["note"] or "") for r in rules)

    # 引擎重启/重复调用只对账，不制造重复行。
    again = alerts.sync_holding_rules(DAY, user_id=1)
    assert again["inserted"] == 0
    assert len(alerts.get_rules(DAY, user_id=1)) == 5


def test_holding_sync_notifies_zone_lower_when_it_sits_above_s1(monkeypatch):
    """持仓的买入区间下沿与 S1 分离时同样会响（加仓点），上沿保持静默。"""
    _init_holdings()
    _add_holding(1, "000530", "冰山冷热")

    def suggest(code: str, **_):
        return {"ok": True, "code": code, "s1": 10.71, "s2": 10.71, "ma5": 11.53,
                "buy_zone": [11.53, 12.06]}

    monkeypatch.setattr(alerts, "suggest_levels", suggest)
    alerts.sync_holding_rules(DAY, user_id=1)

    rules = {(r["line"], r["direction"]): r
             for r in alerts.get_rules(DAY, user_id=1)}
    lo = rules[("buy_zone", "touch")]
    assert (lo["notify"], lo["confirm_bars"]) == (1, 2)
    assert rules[("buy_zone", "cross_above")]["notify"] == 0
    # S1 与最后一道线重合时不再单独喊加仓；S2 本身仍会提醒。
    assert rules[("s1", "touch")]["notify"] == 0
    assert rules[("s2", "break_below")]["notify"] == 1
    # MA5 在 S2 上方时才是更早的减仓线。
    assert rules[("ma5", "break_below")]["notify"] == 1


def test_holding_ma5_below_last_line_stays_silent(monkeypatch):
    """真视通式线位：MA5 低于 S2 时不重复喊减仓，避免“先卖后减”。"""
    _init_holdings()
    _add_holding(1, "603869", "真视通")

    def suggest(code: str, **_):
        return {"ok": True, "code": code, "s1": 14.53, "s2": 14.53,
                "ma5": 12.52}

    monkeypatch.setattr(alerts, "suggest_levels", suggest)
    alerts.sync_holding_rules(DAY, user_id=1)

    rules = {(r["line"], r["direction"]): r
             for r in alerts.get_rules(DAY, user_id=1)}
    assert rules[("s1", "touch")]["notify"] == 0
    assert rules[("s2", "break_below")]["notify"] == 1
    assert rules[("ma5", "break_below")]["notify"] == 0


def test_holding_sync_overrides_journal_semantics(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    alerts.init_db()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, trade_date, created_at)
               VALUES (1,'000001','平安银行','journal','s2','break_below',
                       10.0,0.0025,'tick',?,datetime('now'))""",
            (DAY,))
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)

    out = alerts.sync_holding_rules(DAY, user_id=1)
    assert out["inserted"] == 5
    rules = alerts.get_rules(DAY, user_id=1)
    assert len(rules) == 6
    assert len([r for r in rules if r["source"] == "holding"]) == 5
    active = alerts.get_active_rules(DAY, user_id=1)
    assert {r["source"] for r in active} == {"holding"}


def test_holding_removal_clears_today_auto_rules(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)
    alerts.sync_holding_rules(DAY, user_id=1)

    with db.get_conn() as conn:
        conn.execute("DELETE FROM holdings WHERE user_id=1")
    out = alerts.sync_holding_rules(DAY, user_id=1)

    assert out["deleted"] == 5
    assert alerts.get_rules(DAY, user_id=1) == []


def test_holding_fetch_failure_preserves_existing_rules(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)
    alerts.sync_holding_rules(DAY, user_id=1)

    monkeypatch.setattr(
        alerts, "suggest_levels",
        lambda code, **_: {"ok": False, "reason": "kline_failed", "code": code})
    out = alerts.sync_holding_rules(DAY, user_id=1)

    assert out["failed"] == 1 and out["deleted"] == 0
    assert len(alerts.get_rules(DAY, user_id=1)) == 5


def test_holding_sync_is_user_scoped(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    _add_holding(2, "600519", "贵州茅台")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)

    alerts.sync_holding_rules(DAY, user_id=1)

    assert {r["code"] for r in alerts.get_rules(DAY, user_id=1)} == {"000001"}
    assert alerts.get_rules(DAY, user_id=2) == []


def test_holding_sync_preserves_user_paused_rules(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)
    alerts.sync_holding_rules(DAY, user_id=1)
    paused = next(
        rule for rule in alerts.get_rules(DAY, user_id=1)
        if rule["line"] == "s2"
    )
    alerts.update_manual_rule(paused["id"], status="paused", user_id=1)

    alerts.sync_holding_rules(DAY, user_id=1)

    after = next(
        rule for rule in alerts.get_rules(DAY, user_id=1)
        if rule["line"] == "s2"
    )
    assert after["status"] == "paused"
    assert after["price_level"] == paused["price_level"]


def test_holding_sync_inherits_fired_first_buy_without_duplicate_add(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    alerts.init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, trade_date, status,
                   fired_at, fired_price, created_at)
               VALUES (1,'000001','平安银行','journal','s1','touch',10.0,
                       0.0025,'minute',1,2,?,'fired',
                       '2026-11-10T09:45:00+08:00',10.02,datetime('now'))""",
            (DAY,))
        journal_rule_id = int(cur.lastrowid)
        conn.execute(
            """INSERT INTO alert_events (
                   rule_id, user_id, code, name, trade_date, line, direction,
                   price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (?,1,'000001','平安银行',?,'s1','touch',10.0,10.02,
                       '2026-11-10T09:45:00+08:00','{}','bark',1,1)""",
            (journal_rule_id, DAY))
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)

    alerts.sync_holding_rules(DAY, user_id=1)

    holding_s1 = next(
        r for r in alerts.get_rules(DAY, user_id=1)
        if r["source"] == "holding" and r["line"] == "s1")
    assert holding_s1["status"] == "fired"
    assert holding_s1["fired_at"] == "2026-11-10T09:45:00+08:00"
    assert holding_s1["fired_price"] == 10.02
    assert len(alerts.get_events(DAY, user_id=1)) == 1
    assert all(
        r["line"] != "s1" for r in alerts.get_active_rules(DAY, user_id=1))


def test_clear_holding_restores_journal_observation(monkeypatch):
    _init_holdings()
    _add_holding(1, "000001", "平安银行")
    alerts.init_db()
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, notify, confirm_bars, trade_date, status,
                   created_at)
               VALUES (1,'000001','平安银行','journal','s1','touch',10.0,
                       0.0025,'minute',1,2,?,'armed',datetime('now'))""",
            (DAY,))
    monkeypatch.setattr(alerts, "suggest_levels", _suggest_ok)
    alerts.sync_holding_rules(DAY, user_id=1)
    assert {r["source"] for r in alerts.get_active_rules(DAY, user_id=1)} == {
        "holding",
    }

    with db.get_conn() as conn:
        conn.execute("DELETE FROM holdings WHERE user_id=1")
    alerts.sync_holding_rules(DAY, user_id=1)

    active = alerts.get_active_rules(DAY, user_id=1)
    assert len(active) == 1
    assert active[0]["source"] == "journal" and active[0]["line"] == "s1"
