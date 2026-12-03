"""盯盘 M5 单测：建议线位（suggest_levels 纯计算 + 路由鉴权/降级）、
auto_level 迁移幂等（M4 存量库平滑补列）、POST 线型线方向推导与 auto_level
校验、克隆后自动重算与"改过即冻结"语义。

DB 用 conftest 的临时库；kline 全部注入 mock，不打外网。日K fixture 的
日期固定在 2026-10 月（相对任何真实 now 都是已完成的历史K，判定不受
测试执行日影响）。
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services import alerts, db

SH = ZoneInfo("Asia/Shanghai")
D1 = "2026-11-03"  # 周二
D2 = "2026-11-04"  # 周三
D3 = "2026-11-05"  # 周四


def _kline(*bars) -> dict:
    """[(date, open, low, close)] → stock_kline_with_ma 的返回形状。"""
    rows = [
        {"time": d, "open": str(o), "close": str(c),
         "high": str(max(o, c)), "low": str(low), "volume": "100"}
        for d, o, low, c in bars
    ]
    return {"keys": ["time", "open", "close", "high", "low", "volume"], "rows": rows}


# 6 根历史K：最后一根 2026-10-30（open 7.05 / low 6.88 / close 7.60）
BARS = (
    ("2026-10-23", 6.00, 5.80, 6.10),
    ("2026-10-26", 6.20, 6.00, 6.40),
    ("2026-10-27", 6.30, 6.10, 6.20),
    ("2026-10-28", 6.25, 6.05, 6.50),
    ("2026-10-29", 6.60, 6.30, 6.80),
    ("2026-10-30", 7.05, 6.88, 7.60),
)


# ═══════════════════════ suggest_levels 纯计算 ═══════════════════════

def test_suggest_levels_semantics():
    out = alerts.suggest_levels("600519", kline_fn=lambda code: _kline(*BARS))
    assert out["ok"] is True and out["code"] == "600519"
    # s1=最新已完成K开盘、s2=该K最低、ma5=近5收盘均值（含该K）
    assert out["s1"] == 7.05 and out["s2"] == 6.88
    assert out["ma5"] == pytest.approx((6.20 + 6.50 + 6.80 + 7.60 + 6.40) / 5)
    # 买入区间 = [max(s1, ma5), last_close×0.98]
    assert out["buy_zone"][0] == max(out["s1"], out["ma5"])
    assert out["buy_zone"][1] == round(7.60 * 0.98, 2)
    assert out["last_close"] == 7.60 and out["last_date"] == "2026-10-30"
    # 近 20 日参考区间给价格轴使用；当前样本不足 20 根，按全部已完成 K 计
    assert out["recent_high"] == 7.60 and out["recent_low"] == 5.80
    assert out["recent_days"] == len(BARS)


def test_suggest_levels_drops_incomplete_today_bar():
    """盘中（15:00 前）日K里的当日行是进行中的 bar，须剔除取前一根。"""
    with_today = _kline(*BARS, ("2026-11-05", 7.70, 7.65, 7.68))
    during = alerts.suggest_levels(
        "600519", kline_fn=lambda code: with_today,
        now=datetime(2026, 11, 5, 10, 0, tzinfo=SH))
    assert during["ok"] is True
    assert during["s1"] == 7.05 and during["last_date"] == "2026-10-30"

    # 15:00 收盘后当日K已完成，取当日行
    after = alerts.suggest_levels(
        "600519", kline_fn=lambda code: with_today,
        now=datetime(2026, 11, 5, 15, 30, tzinfo=SH))
    assert after["s1"] == 7.70 and after["s2"] == 7.65
    assert after["ma5"] == round((6.20 + 6.50 + 6.80 + 7.60 + 7.68) / 5, 2)
    assert after["last_close"] == 7.68 and after["last_date"] == "2026-11-05"


def test_suggest_levels_degrades_on_bad_input():
    # 代码非法
    assert alerts.suggest_levels("abc")["reason"] == "bad_code"
    # 有效K不足 5 根（次新股/长停）
    few = alerts.suggest_levels("600519", kline_fn=lambda code: _kline(*BARS[:4]))
    assert few["ok"] is False and few["reason"] == "insufficient_bars"
    assert few["bars"] == 4
    # 空 rows / 上游异常都降级为 ok=False，不抛
    empty = alerts.suggest_levels(
        "600519", kline_fn=lambda code: {"keys": [], "rows": []})
    assert empty["ok"] is False and empty["reason"] == "kline_empty"

    def boom(code):
        raise RuntimeError("upstream down")
    failed = alerts.suggest_levels("600519", kline_fn=boom)
    assert failed["ok"] is False and failed["reason"] == "kline_failed"


# ═══════════════════════ auto_level 迁移幂等 ═══════════════════════

_LEGACY_SCHEMA = """
CREATE TABLE alert_rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL DEFAULT 1,
  code TEXT NOT NULL, name TEXT NOT NULL,
  source TEXT NOT NULL, line TEXT NOT NULL, direction TEXT NOT NULL,
  price_level REAL NOT NULL, tolerance REAL NOT NULL DEFAULT 0.0025,
  confirm TEXT NOT NULL, trade_date TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'armed',
  fired_at TEXT, fired_price REAL,
  note TEXT, created_at TEXT NOT NULL
)
"""


def test_auto_level_migration_on_legacy_db(tmp_path, monkeypatch):
    """M4 存量库（无 auto_level 列）init_db 平滑补列，重复执行幂等。"""
    legacy = tmp_path / "legacy.db"
    monkeypatch.setattr(db, "DB_PATH", legacy)
    with db.get_conn() as conn:  # 造一个 M4 形态的旧库 + 存量数据
        conn.executescript(_LEGACY_SCHEMA)
        conn.execute(
            "INSERT INTO alert_rules (code, name, source, line, direction,"
            " price_level, confirm, trade_date, created_at)"
            " VALUES ('600519','贵州茅台','manual','custom','break_below',"
            "1500.0,'tick','2026-11-03',datetime('now'))")

    alerts.init_db()  # 迁移：补列
    with db.get_conn() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(alert_rules)")}
        assert "auto_level" in cols
        row = conn.execute(
            "SELECT price_level, auto_level FROM alert_rules WHERE code='600519'"
        ).fetchone()
    assert row["price_level"] == 1500.0 and row["auto_level"] == 0  # 存量数据不动

    alerts.init_db()  # 幂等：对已含列的库再跑不炸
    alerts.init_db()
    # 迁移后的表可正常写入线型线（auto_level 生效）
    rule, created = alerts.create_manual_rule(
        code="600519", line="s1", price_level=7.05, auto_level=1, trade_date=D3)
    assert created is True and rule["auto_level"] == 1


# ═══════════════════════ POST：线型线推导 + auto_level 校验 ═══════════════════════

def test_create_line_rules_derive_direction_confirm():
    # s1/s2/ma5 缺省 direction：按 _LINE_DEFAULTS 推导
    s1, created = alerts.create_manual_rule(
        code="600519", name="贵州茅台", line="s1", price_level=7.05,
        auto_level=1, trade_date=D1)
    assert created is True
    assert s1["direction"] == "touch" and s1["confirm"] == "minute"
    assert s1["auto_level"] == 1 and s1["source"] == "manual"

    s2, _ = alerts.create_manual_rule(
        code="600519", line="s2", price_level=6.88, trade_date=D1)
    assert s2["direction"] == "break_below" and s2["confirm"] == "tick"
    assert s2["auto_level"] == 0  # 未显式给 → 不自动重算

    ma5, _ = alerts.create_manual_rule(
        code="600519", line="ma5", price_level=6.4, auto_level=1, trade_date=D1)
    assert ma5["direction"] == "break_below" and ma5["auto_level"] == 1

    # 显式给出与线型一致的 direction 可接受；冲突方向 400
    ok, _ = alerts.create_manual_rule(
        code="000001", line="s1", direction="touch", price_level=11.0, trade_date=D1)
    assert ok["direction"] == "touch"
    with pytest.raises(alerts.RuleError) as ei:
        alerts.create_manual_rule(
            code="000001", line="s1", direction="break_below",
            price_level=11.0, trade_date=D1)
    assert ei.value.status_code == 400

    # 幂等：同日同股同线型同方向同价位返回已有规则
    again, created_again = alerts.create_manual_rule(
        code="600519", line="s1", price_level=7.05, trade_date=D1)
    assert created_again is False and again["id"] == s1["id"]
    # 同价位不同线型不算同键
    other, _ = alerts.create_manual_rule(
        code="600519", line="s2", price_level=7.05, trade_date=D1)
    assert other["id"] != s1["id"]


def test_create_line_rules_validate_auto_level_and_lines():
    for kwargs in (
        dict(line="buy_zone", price_level=7.0),            # 手动规则不收 buy_zone
        dict(line="custom", price_level=7.0),              # custom 缺 direction
        dict(line="custom", direction="break_below",
             price_level=7.0, auto_level=1),                # custom 不可 auto_level
        dict(line="s1", price_level=7.0, auto_level=2),    # auto_level 非 0/1
        dict(line="s2", price_level=7.0, direction="weird"),  # 非法 direction
    ):
        with pytest.raises(alerts.RuleError) as ei:
            alerts.create_manual_rule(code="600519", trade_date=D1, **kwargs)
        assert ei.value.status_code == 400


# ═══════════════════════ 克隆后自动重算 + 改过即冻结 ═══════════════════════

def _bars(*extra):
    """BARS 再追加若干新K（保持时间递增），供"次日重算"场景用。"""
    return BARS + tuple(extra)


_D2_KLINE = _kline(*_bars(("2026-11-02", 7.20, 6.95, 7.40)))   # 新K：open 7.2 / low 6.95
_D3_KLINE = _kline(*_bars(("2026-11-02", 7.20, 6.95, 7.40),
                          ("2026-11-03", 7.30, 6.99, 7.50)))   # 再新一根：open 7.3 / low 6.99


def test_recalc_updates_cloned_auto_rules():
    """D1 建的 auto 线型规则 → D2 克隆后按最新日K重算线位。"""
    alerts.create_manual_rule(code="600519", name="贵州茅台", line="s1",
                              price_level=7.0, auto_level=1, trade_date=D1)
    alerts.create_manual_rule(code="600519", line="s2",
                              price_level=6.8, auto_level=1, trade_date=D1)
    alerts.create_manual_rule(code="600519", direction="break_below",
                              price_level=6.5, trade_date=D1)  # custom：永不重算

    assert alerts.clone_manual_rules(D2) == 3
    result = alerts.recalc_auto_levels(D2, kline_fn=lambda code: _D2_KLINE)
    assert result == {"updated": 2, "kept": 0, "codes": 1}

    rules = {r["line"]: r for r in alerts.get_rules(D2)}
    assert rules["s1"]["price_level"] == 7.2    # 克隆时带旧值 7.0 → 重算为最新开盘
    assert rules["s2"]["price_level"] == 6.95   # 旧值 6.8 → 最新最低
    assert rules["s1"]["auto_level"] == 1       # 重算不改 auto_level（不算"用户改过"）
    assert rules["custom"]["price_level"] == 6.5  # custom 规则不被重算

    # 幂等：建议值未变时重复重算不写库、不计数
    again = alerts.recalc_auto_levels(D2, kline_fn=lambda code: _D2_KLINE)
    assert again == {"updated": 0, "kept": 0, "codes": 1}


def test_recalc_keeps_old_level_on_failure_and_mixed_codes():
    """kline 失败的股票保留旧线位（WARNING 不中断），成功的股票照常更新。"""
    alerts.create_manual_rule(code="600519", line="s1", price_level=7.0,
                              auto_level=1, trade_date=D1)
    alerts.create_manual_rule(code="000001", name="平安银行", line="s1",
                              price_level=11.0, auto_level=1, trade_date=D1)
    alerts.clone_manual_rules(D2)

    def kline_by_code(code):
        if code == "000001":
            raise RuntimeError("upstream down")
        return _D2_KLINE

    result = alerts.recalc_auto_levels(D2, kline_fn=kline_by_code)
    assert result == {"updated": 1, "kept": 1, "codes": 2}
    rules = {r["code"]: r for r in alerts.get_rules(D2)}
    assert rules["600519"]["price_level"] == 7.2
    assert rules["000001"]["price_level"] == 11.0  # 失败保留旧值


def test_patch_price_level_freezes_next_day_recalc():
    """用户改过线位（PATCH price_level）→ auto_level 置 0，次日克隆不再重算。"""
    rid = alerts.create_manual_rule(code="600519", line="s1", price_level=7.0,
                                    auto_level=1, trade_date=D1)[0]["id"]
    alerts.create_manual_rule(code="600519", line="s2", price_level=6.8,
                              auto_level=1, trade_date=D1)

    # D2：克隆 + 重算（s1 → 7.2）
    alerts.clone_manual_rules(D2)
    alerts.recalc_auto_levels(D2, kline_fn=lambda code: _D2_KLINE)
    frozen = next(r for r in alerts.get_rules(D2) if r["line"] == "s1")
    assert frozen["price_level"] == 7.2 and frozen["auto_level"] == 1

    # 用户在 D2 改了 s1 线位 → 冻结
    patched = alerts.update_manual_rule(frozen["id"], price_level=7.15)
    assert patched["price_level"] == 7.15 and patched["auto_level"] == 0
    with pytest.raises(alerts.RuleError):  # 非法线位 400
        alerts.update_manual_rule(frozen["id"], price_level=0)

    # D3：克隆带走冻结态（auto_level=0、线位 7.15），重算只刷新未冻结的 s2
    assert alerts.clone_manual_rules(D3) == 2
    result = alerts.recalc_auto_levels(D3, kline_fn=lambda code: _D3_KLINE)
    assert result == {"updated": 1, "kept": 0, "codes": 1}
    rules = {r["line"]: r for r in alerts.get_rules(D3)}
    assert rules["s1"]["price_level"] == 7.15 and rules["s1"]["auto_level"] == 0
    assert rules["s2"]["price_level"] == 6.99 and rules["s2"]["auto_level"] == 1


def test_reclone_after_price_change_no_duplicate_line_rule():
    """改值后当日重跑 clone（进程重启形态）不得重复插入线型规则。

    幂等键对线型线不含 price_level：克隆+重算+用户改值（或 PATCH 冻结）
    之后当日再跑 clone_manual_rules，旧价规则应被判重跳过——否则
    s1 会出现 auto 旧价 + frozen 新价两条（重算后甚至是同价两条）。
    """
    alerts.create_manual_rule(code="600519", line="s1", price_level=7.0,
                              auto_level=1, trade_date=D1)
    alerts.create_manual_rule(code="600519", line="s2", price_level=6.8,
                              auto_level=1, trade_date=D1)
    assert alerts.clone_manual_rules(D2) == 2
    alerts.recalc_auto_levels(D2, kline_fn=lambda code: _D2_KLINE)

    # 用户改 s1 线位 → 冻结；进程重启后 clone 当日重跑（_manual_cloned_date 归零）
    s1 = next(r for r in alerts.get_rules(D2) if r["line"] == "s1")
    alerts.update_manual_rule(s1["id"], price_level=7.15)
    assert alerts.clone_manual_rules(D2) == 0  # 全部判重，不翻倍

    rules = alerts.get_rules(D2)
    assert len([r for r in rules if r["line"] == "s1"]) == 1
    assert rules[[r["line"] for r in rules].index("s1")]["price_level"] == 7.15
    # 重算也只认 auto_level=1 的 s2，冻结的 s1 不再被动
    assert alerts.recalc_auto_levels(D2, kline_fn=lambda code: _D2_KLINE) == {
        "updated": 0, "kept": 0, "codes": 1}


# ═══════════════════════ 引擎：克隆后触发重算（接线） ═══════════════════════

def test_engine_triggers_recalc_after_clone(monkeypatch):
    from datetime import timedelta

    calls: list[str] = []
    monkeypatch.setattr(
        alerts, "recalc_auto_levels",
        lambda trade_date, **kw: calls.append(trade_date) or {"updated": 0})
    alerts.create_manual_rule(code="600519", line="s1", price_level=7.0,
                              auto_level=1, trade_date=D1)

    class Clock:
        def __init__(self, start):
            self.now = start

        def __call__(self):
            return self.now

    clock = Clock(datetime.fromisoformat(f"{D2}T09:10:00").replace(tzinfo=SH))

    async def fake_sleep(seconds: float) -> None:
        clock.now = clock.now + timedelta(seconds=seconds)

    engine = alerts.MonitorEngine(
        now_fn=clock, quote_fn=lambda codes: {},
        intraday_fn=lambda code: {"date": D2, "points": []},
        sleep_fn=fake_sleep, sync_fn=lambda d: {"ok": True},
        push_fn=lambda *a, **k: False)
    asyncio.run(engine.run(max_ticks=2))

    assert calls == [D2]  # 克隆后当日恰好触发一次自动线位重算


# ═══════════════════════ 路由：suggest 鉴权/降级；POST/PATCH 新字段 ═══════════════════════

def test_suggest_route_auth_and_degrade(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    with TestClient(main.app) as c:
        # 未授权 401
        assert c.get("/api/alerts/suggest?code=600519").status_code == 401
        token = c.post("/api/auth/register",
                       json={"username": "alerts_suggest", "password": "secret1"}
                       ).json()["token"]
        admin_token = admin_service.create_admin_session()
        h = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}

        # 正常：mock 日K（路由层鉴权 + 归一化 + 值透传）
        monkeypatch.setattr(alerts, "_suggest_kline", lambda code: _kline(*BARS))
        r = c.get("/api/alerts/suggest?code=SH600519", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["code"] == "600519"
        assert body["s1"] == 7.05 and body["s2"] == 6.88

        # 降级：空 K / 上游异常 / 数据不足 / 坏代码 → 全部 200 + ok=False（不 500）
        monkeypatch.setattr(alerts, "_suggest_kline",
                            lambda code: {"keys": [], "rows": []})
        assert c.get("/api/alerts/suggest?code=600519", headers=h
                     ).json()["reason"] == "kline_empty"

        def boom(code):
            raise RuntimeError("upstream down")
        monkeypatch.setattr(alerts, "_suggest_kline", boom)
        assert c.get("/api/alerts/suggest?code=600519", headers=h
                     ).json()["reason"] == "kline_failed"

        monkeypatch.setattr(alerts, "_suggest_kline", lambda code: _kline(*BARS[:4]))
        assert c.get("/api/alerts/suggest?code=600519", headers=h
                     ).json()["reason"] == "insufficient_bars"

        assert c.get("/api/alerts/suggest?code=abc", headers=h
                     ).json()["reason"] == "bad_code"


def test_line_rules_route_and_patch_price_level(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service

    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    with TestClient(main.app) as c:
        token = c.post("/api/auth/register",
                       json={"username": "alerts_line", "password": "secret1"}
                       ).json()["token"]
        admin_token = admin_service.create_admin_session()
        h = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}

        # POST：线型线不传 direction → 推导；auto_level 落库
        r = c.post("/api/alerts/rules", headers=h,
                   json={"code": "600519", "name": "贵州茅台", "line": "s1",
                         "price_level": 7.05, "auto_level": 1})
        assert r.status_code == 200
        rule = r.json()["rule"]
        assert rule["direction"] == "touch" and rule["confirm"] == "minute"
        assert rule["auto_level"] == 1

        # POST：冲突 direction / custom+auto_level / custom 缺 direction → 400
        assert c.post("/api/alerts/rules", headers=h,
                      json={"code": "600519", "line": "s1",
                            "direction": "break_below", "price_level": 7.0}
                      ).status_code == 400
        assert c.post("/api/alerts/rules", headers=h,
                      json={"code": "600519", "direction": "break_below",
                            "price_level": 7.0, "auto_level": 1}
                      ).status_code == 400
        assert c.post("/api/alerts/rules", headers=h,
                      json={"code": "600519", "price_level": 7.0}
                      ).status_code == 400

        # PATCH：改线位即冻结（auto_level → 0），值非法 400
        r = c.patch(f"/api/alerts/rules/{rule['id']}", headers=h,
                    json={"price_level": 7.15})
        assert r.status_code == 200
        patched = r.json()["rule"]
        assert patched["price_level"] == 7.15 and patched["auto_level"] == 0
        assert c.patch(f"/api/alerts/rules/{rule['id']}", headers=h,
                       json={"price_level": -1}).status_code == 400
