"""盘中建议买入区间：下沿 = max(今日开盘价, 五日线含现价)，上沿 = 现价。"""
from __future__ import annotations

import pytest

import cache
from services import alerts

# conftest 把 alerts.prior_closes 换成了不外呼的桩；这里在导入时留住真函数，单独测它
REAL_PRIOR_CLOSES = alerts.prior_closes

# 冰山冷热 2026-11-17 至 11-23 的收盘价；近 4 根合计 49.39
CLOSES = (11.85, 12.41, 11.17, 12.29, 13.52)
LEVELS = {"s1": 12.52, "s2": 12.0, "ma5": 12.25, "buy_lo": 12.52, "buy_hi": 13.25,
          "gap_limit": 5.0}


def _quote(price, *, open_=13.56, last_close=13.52):
    return {"price": price, "open": open_, "last_close": last_close,
            "quote_time": "20261124101500"}


def _zone(price, *, role="journal", levels=LEVELS, closes=CLOSES, **quote):
    return alerts.suggest_intraday_zone(role, levels, _quote(price, **quote), closes)


def test_todays_open_is_the_lower_edge_when_it_sits_above_ma5():
    zone = _zone(14.20)

    assert zone["status"] == "active"
    assert (zone["low"], zone["high"], zone["basis"]) == (13.56, 14.20, "open")
    assert zone["ma5"] == pytest.approx(12.718)      # (49.39 + 14.20) / 5
    assert zone["ma5_source"] == "live"
    assert zone["distance_pct"] == pytest.approx(4.72)


def test_ma5_becomes_the_lower_edge_when_the_open_is_below_it():
    zone = _zone(12.80, open_=12.00)

    assert zone["status"] == "active"
    assert zone["low"] == pytest.approx(12.438)      # (49.39 + 12.80) / 5
    assert zone["basis"] == "ma5"
    assert zone["distance_pct"] == pytest.approx(2.91)


def test_price_at_the_lower_edge_is_the_pullback_signal():
    assert _zone(13.59)["status"] == "at_low"        # 开盘价 13.56 的容差带内
    assert _zone(13.57)["status"] == "at_low"


def test_price_below_the_lower_edge_is_not_recommended():
    zone = _zone(13.30)

    assert zone["status"] == "below_low"
    assert zone["distance_pct"] == pytest.approx(-1.92)


def test_falls_back_to_the_plan_ma5_without_daily_closes():
    zone = _zone(14.20, closes=())

    assert zone["status"] == "active"
    assert (zone["ma5"], zone["ma5_source"]) == (12.25, "plan")
    assert zone["low"] == 13.56


def test_is_unavailable_without_any_ma5():
    levels = {k: v for k, v in LEVELS.items() if k != "ma5"}

    assert _zone(14.20, levels=levels, closes=())["status"] == "unavailable"


def test_is_pending_before_the_quote_or_the_open_exists():
    assert _zone(None)["status"] == "pending"
    pending_open = _zone(13.52, open_=0.0)

    assert pending_open["status"] == "pending"
    assert pending_open["low"] is None and pending_open["open"] is None


def test_watch_stock_gap_above_limit_is_chase_until_back_in_report_zone():
    # 今开 14.30 = 高开 5.77%，超过不追阈值 5%；仍在日报区间上沿 13.25 上方 → 不追
    assert _zone(14.40, open_=14.30)["status"] == "chase"
    # 回落到日报区间内之后恢复判断：此时现价低于下沿 14.30 → 不建议
    assert _zone(13.20, open_=14.30)["status"] == "below_low"
    # 持仓没有高开不追阈值，只看下沿
    assert _zone(14.40, open_=14.30, role="holding")["status"] == "active"


def test_prior_closes_skip_today_and_cache_a_failed_fetch(monkeypatch):
    cache.clear_cache()
    rows = [
        {"time": "2026-11-18", "open": 11.52, "low": 10.85, "close": 12.41},
        {"time": "2026-11-20", "open": 10.71, "low": 10.71, "close": 12.29},
        {"time": "2026-11-23", "open": 12.52, "low": 12.0, "close": 13.52},
        {"time": "2026-11-24", "open": 13.56, "low": 13.40, "close": 14.20},   # 当日未完成
    ]
    monkeypatch.setattr(alerts, "_suggest_kline", lambda code: {"rows": rows})

    assert REAL_PRIOR_CLOSES("000530", "2026-11-24") == (12.41, 12.29, 13.52)
    assert REAL_PRIOR_CLOSES("abc", "2026-11-24") == ()

    def boom(code):
        raise alerts._KlineUnavailable(code)

    monkeypatch.setattr(alerts, "_suggest_kline", boom)
    assert REAL_PRIOR_CLOSES("600036", "2026-11-24") == ()
