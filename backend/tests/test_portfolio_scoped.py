import pytest

from services import auth, portfolio


def setup_function():
    portfolio.init_db()
    auth.init_auth_tables()
    auth.ensure_user_id_columns()


def test_holdings_isolated_between_users():
    u1 = auth.register("uu1", "secret1")
    u2 = auth.register("uu2", "secret1")
    portfolio.add_holding(u1, "sh600000", 10.0, 100, "浦发")
    assert len(portfolio.list_holdings(u1)) == 1
    assert portfolio.list_holdings(u2) == []


def test_cannot_delete_others_holding():
    u1 = auth.register("uu1", "secret1")
    u2 = auth.register("uu2", "secret1")
    hid = portfolio.add_holding(u1, "sh600000", 10.0, 100, "浦发")
    portfolio.delete_holding(u2, hid)        # u2 无权，应无效果
    assert len(portfolio.list_holdings(u1)) == 1
    portfolio.delete_holding(u1, hid)
    assert portfolio.list_holdings(u1) == []


def test_trade_buy_creates_scoped_holding():
    u1 = auth.register("uu1", "secret1")
    res = portfolio.record_trade(u1, "sh600000", "浦发", "buy", 10.0, 100, "2026-06-01")
    assert res["holding"]["shares"] == 100
    u2 = auth.register("uu2", "secret1")
    assert portfolio.list_holdings(u2) == []


def test_sell_more_than_held_raises():
    u1 = auth.register("uu1", "secret1")
    portfolio.record_trade(u1, "sh600000", "浦发", "buy", 10.0, 100, "2026-06-01")
    with pytest.raises(ValueError):
        portfolio.record_trade(u1, "sh600000", "浦发", "sell", 11.0, 200, "2026-06-02")


def test_today_buy_is_t1_locked_and_unlocks_next_day():
    user_id = auth.register("t1lock", "secret1")
    portfolio.record_trade(
        user_id, "600000", "浦发", "buy", 10.0, 500, "2026-06-01")

    today = portfolio.holding_availability(user_id, "2026-06-01")["600000"]
    assert today == {
        "trade_date": "2026-06-01",
        "shares": 500.0,
        "today_buy_shares": 500.0,
        "sellable_shares": 0.0,
        "locked_shares": 500.0,
        "t1_locked": True,
    }
    with pytest.raises(ValueError, match="T\\+1"):
        portfolio.record_trade(
            user_id, "600000", "浦发", "sell", 10.5, 100, "2026-06-01")

    next_day = portfolio.holding_availability(user_id, "2026-06-02")["600000"]
    assert next_day["sellable_shares"] == 500.0
    assert next_day["locked_shares"] == 0.0
    assert next_day["t1_locked"] is False
    portfolio.record_trade(
        user_id, "600000", "浦发", "sell", 10.5, 500, "2026-06-02")


def test_previous_holding_and_today_buy_split_sellable_shares():
    user_id = auth.register("mixedlock", "secret1")
    portfolio.record_trade(
        user_id, "600000", "浦发", "buy", 9.0, 100, "2026-06-01")
    portfolio.record_trade(
        user_id, "600000", "浦发", "buy", 10.0, 100, "2026-06-02")

    availability = portfolio.holding_availability(
        user_id, "2026-06-02")["600000"]
    assert availability["shares"] == 200.0
    assert availability["sellable_shares"] == 100.0
    assert availability["locked_shares"] == 100.0

    portfolio.record_trade(
        user_id, "600000", "浦发", "sell", 10.5, 100, "2026-06-02")
    remaining = portfolio.holding_availability(user_id, "2026-06-02")["600000"]
    assert remaining["shares"] == 100.0
    assert remaining["sellable_shares"] == 0.0
    assert remaining["locked_shares"] == 100.0


def test_manual_today_buy_snapshot_is_t1_locked():
    user_id = auth.register("snapshotlock", "secret1")
    portfolio.add_holding(
        user_id, "600000", 10.0, 300, "浦发",
        pnl_start_date="2026-06-01",
        pnl_start_shares=300,
        pnl_start_cash=3000,
    )

    availability = portfolio.holding_availability(
        user_id, "2026-06-01")["600000"]
    assert availability["sellable_shares"] == 0.0
    assert availability["locked_shares"] == 300.0
    with pytest.raises(ValueError, match="T\\+1"):
        portfolio.record_trade(
            user_id, "600000", "浦发", "sell", 10.1, 100, "2026-06-01")


def test_trade_stats_scoped():
    u1 = auth.register("uu1", "secret1")
    portfolio.record_trade(u1, "sh600000", "浦发", "buy", 10.0, 100, "2026-06-01")
    stats = portfolio.trade_stats_by_code(u1)
    assert stats["sh600000"]["trade_count"] == 1


def test_trades_by_date_aggregates_buy_and_sell():
    u1 = auth.register("uu1", "secret1")
    portfolio.record_trade(u1, "sh600000", "浦发", "buy", 10.0, 100, "2026-06-29")
    portfolio.record_trade(u1, "sh600000", "浦发", "buy", 12.0, 100, "2026-06-30")
    portfolio.record_trade(u1, "sh600000", "浦发", "sell", 13.0, 50, "2026-06-30")
    agg = portfolio.trades_by_date(u1, "2026-06-30")["sh600000"]
    assert agg["buy_shares"] == 100
    # buy_cash/sell_cash 是扣除手续费后的净现金流：买入 1200 + 佣金 5 = 1205；
    # 卖出 650 - (佣金5+印花税0.33) = 644.67
    assert agg["buy_cash"] == 1205.0
    assert agg["sell_shares"] == 50
    assert agg["sell_cash"] == 644.67
    # 6-29 当天只有一笔买入
    assert portfolio.trades_by_date(u1, "2026-06-29")["sh600000"]["buy_shares"] == 100
    assert "sh600000" not in portfolio.trades_by_date(u1, "2026-06-28")


def test_list_holdings_preserves_row_shares_and_dedupe_holdings_merges_raw_duplicates():
    from services import db

    u1 = auth.register("dedupe_u1", "secret1")
    portfolio.record_trade(u1, "000530", "冰山冷热", "buy", 16.55, 200, "2026-11-27")
    with db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO holdings (user_id, code, name, cost, shares, "
            "pnl_start_date, pnl_start_shares, pnl_start_cash) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (u1, "000530", "冰山冷热", 14.78, 200, "2026-12-03", 200, 2956.0),
        )
        dup_id = cur.lastrowid
        conn.execute(
            "UPDATE portfolio_trades SET holding_id=? WHERE user_id=? AND code=?",
            (dup_id, u1, "000530"),
        )

    listed = portfolio.list_holdings(u1, "2026-12-03")
    assert [row["shares"] for row in listed] == [200.0, 200.0]

    merged_count = portfolio.dedupe_holdings(u1)
    assert merged_count == 1
    assert portfolio.dedupe_holdings(u1) == 0

    after = portfolio.list_holdings(u1, "2026-12-03")
    assert len(after) == 1
    assert after[0]["shares"] == 400.0
    assert after[0]["cost"] == pytest.approx(15.6775)
    assert after[0]["sellable_shares"] == 200.0
    assert after[0]["locked_shares"] == 200.0

    trades = portfolio.list_trades(u1, "000530")
    assert len(trades) == 1
    assert trades[0]["holding_id"] == after[0]["id"]
