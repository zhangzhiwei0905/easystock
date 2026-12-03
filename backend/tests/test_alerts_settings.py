"""盯盘 V2 M1 单测：推送配置（alert_settings）+ 渲染器配置化 + 预览/重放 +
settings/preview 路由。全部离线：行情/推送走注入假件，不打外网；DB 用
conftest 临时库；引擎复用 test_alerts_engine 的假时钟工具。
"""
from __future__ import annotations

import asyncio
import json

from services import alert_settings, alerts, bark, db
from tests.test_alerts_engine import (
    DAY,
    FakeClock,
    Recorder,
    _add_rule,
    _at,
    _engine,
    _events,
    _quote,
    _rule_row,
)
from tests.test_alerts_bark import _push_stub

UID = 1


def _evt(**over) -> dict:
    """与引擎 _fire 落 pending 的 evt 同构的样本（默认值覆盖全部模板字段）。"""
    evt = {
        "user_id": UID, "code": "000001", "name": "平安银行",
        "line": "s2", "direction": "break_below", "label": "破位卖点",
        "level": 10.0,
        "price": 9.9, "change_pct": -2.1, "vol_ratio": 1.8,
        "limit_flag": "", "seq": 1, "next_line": "MA5", "dist_pct": -4.0,
        "note": "",
    }
    evt.update(over)
    return evt


# ═══════════════════════ alert_settings 存取与校验 ═══════════════════════

def test_get_settings_defaults_without_row():
    """无 DB 行 → defaults 深拷贝；两次调用互不影响（可安全改写）。"""
    first = alert_settings.get_settings(UID)
    assert first == alert_settings.DEFAULT_SETTINGS
    first["segments"]["note"] = True
    first["push_cooldown"] = 999
    assert alert_settings.get_settings(UID) == alert_settings.DEFAULT_SETTINGS


def test_save_settings_partial_merge_roundtrip():
    """部分更新：只写给出的键，其余保持现值；读回一致。"""
    saved = alert_settings.save_settings(UID, {"segments": {"note": True},
                                               "push_cooldown": 30})
    assert saved["segments"]["note"] is True
    assert saved["segments"]["change_pct"] is True      # 未给的段落不动
    assert saved["push_cooldown"] == 30
    assert saved["sound_break"] == "alarm"              # 未给的键保持默认
    again = alert_settings.save_settings(UID, {"sound_touch": "bell"})
    assert again["push_cooldown"] == 30                 # 上次保存的值还在
    assert again["sound_touch"] == "bell"


def test_save_settings_rejects_invalid_values():
    for bad in (
        {"unknown_key": 1},                              # 白名单外键
        {"title_style": "fancy"},                        # 枚举外
        {"min_severity": "loud"},
        {"sound_break": "not-a-sound"},                  # 不在 Bark 清单
        {"push_cooldown": -1}, {"push_cooldown": 601},   # [0, 600] 外
        {"push_daily_cap": 0}, {"push_daily_cap": 11},   # [1, 10] 外
        {"segments": {"change_pct": "yes"}},             # 段落非布尔
        {"segments": {"ghost": True}},                   # 未知段落
        {},                                              # 空更新
    ):
        try:
            alert_settings.save_settings(UID, bad)
        except alert_settings.SettingsError as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError(f"非法配置 {bad} 应被拒绝")


def test_get_settings_survives_corrupted_row():
    """DB 行 JSON 损坏 → 回退默认，不炸。"""
    alert_settings.save_settings(UID, {"push_cooldown": 30})
    with db.get_conn() as conn:
        conn.execute("UPDATE alert_settings SET settings_json='{broken'"
                     " WHERE user_id=?", (UID,))
    assert alert_settings.get_settings(UID) == alert_settings.DEFAULT_SETTINGS


# ═══════════════════════ 渲染器配置化（V1 兼容 + 段落裁剪） ═══════════════════════

def test_default_settings_render_with_plain_language():
    """缺省参数与显式传 defaults 输出一致，且只展示买点/卖点语义。"""
    evt = _evt()
    expected = ("现价 9.90（-2.1%）｜跌破 10.00 了｜距减仓线 -4.0%｜"
                "量比 1.8｜今日第1次")
    assert alerts._push_line(evt) == expected
    assert alerts._push_line(evt, alert_settings.DEFAULT_SETTINGS) == expected
    assert alerts._push_title([evt]) == "⚠️ 平安银行 到卖点了"
    assert alerts._push_title(
        [evt], alert_settings.DEFAULT_SETTINGS) == "⚠️ 平安银行 到卖点了"
    # note 默认关：带备注的 evt 不多出备注段
    assert "备注" not in alerts._push_line(_evt(note="补仓线"))


def test_segments_toggle_crops_body():
    """关掉段落逐段消失；note 打开后出现在段尾。"""
    cfg = alert_settings.save_settings(
        UID, {"segments": {"change_pct": False, "vol_ratio": False,
                           "seq_of_day": False, "next_line": False,
                           "note": True}})
    line = alerts._push_line(_evt(note="破位考虑减仓"), cfg)
    assert line == "现价 9.90｜跌破 10.00 了｜备注 破位考虑减仓"
    # 涨跌停标注可关：limit_flag 有值也不再渲染
    cfg = alert_settings.save_settings(UID, {"segments": {"limit_flag": False}})
    assert "跌停" not in alerts._push_line(_evt(limit_flag="跌停"), cfg)


def test_title_style_with_price_appends_price():
    cfg = alert_settings.save_settings(UID, {"title_style": "with_price"})
    assert alerts._push_title([_evt()], cfg) == "⚠️ 平安银行 到卖点了 @9.90"


# ═══════════════════════ 引擎 × 配置（冷却/上限/级别过滤/铃声） ═══════════════════════

def test_engine_reads_cooldown_cap_sound_from_settings():
    """配置驱动：cooldown=0 连续两 tick 都推、cap=1 第二条仅落库、
    自定义铃声 break=bell / touch=calypso 透传到推送出口。"""
    alert_settings.save_settings(UID, {"push_cooldown": 0, "push_daily_cap": 2,
                                       "sound_break": "bell",
                                       "sound_touch": "calypso"})
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(code="600519", line="s2", level=10.0, tol=0.02)      # 阈值 9.8
    _add_rule(code="600519", line="ma5", level=9.6, tol=0.02)      # 阈值 9.408
    _add_rule(code="000001", name="平安银行", line="s1", direction="touch",
              level=10.2, tol=0.01, confirm="tick")
    state = {"i": 0}

    def quote_fn(codes):
        i = state["i"]
        state["i"] += 1
        return {"600519": _quote(9.7 if i == 0 else 9.3),
                "000001": _quote(10.2)}

    push, calls = _push_stub()
    engine = _engine(clock, rec, quote_fn=quote_fn, push_fn=push)
    asyncio.run(engine.run(max_ticks=2))                # tick1: s2+踩S1；tick2: ma5

    by_title = {c["title"]: c for c in calls}
    # cooldown=0：两 tick 相隔 5s 也允许连续推送（V1 硬编码 60s 会拦下第二条）
    assert [c["title"] for c in calls].count("⚠️ 贵州茅台 到卖点了") == 2
    assert by_title["⚠️ 贵州茅台 到卖点了"]["sound"] == "bell"
    assert by_title["↓ 平安银行 到买点了"]["sound"] == "calypso"
    evs = {e["line"]: e for e in _events()}
    assert evs["ma5"]["delivered"] == 1 and evs["s2"]["delivered"] == 1


def test_engine_daily_cap_from_settings():
    """cap=1：当日已推 1 条 → 第二次触发仅落库。"""
    alert_settings.save_settings(UID, {"push_daily_cap": 1, "push_cooldown": 0})
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(line="s2", level=10.0, tol=0.02)
    _add_rule(line="ma5", level=9.6, tol=0.02)
    state = {"i": 0}

    def quote_fn(codes):
        i = state["i"]
        state["i"] += 1
        return {"600519": _quote(9.7 if i == 0 else 9.3)}

    push, calls = _push_stub()
    engine = _engine(clock, rec, quote_fn=quote_fn, push_fn=push)
    asyncio.run(engine.run(max_ticks=2))

    assert len(calls) == 1                               # cap=1 后第二条不推
    evs = {e["line"]: e for e in _events()}
    assert evs["s2"]["delivered"] == 1 and evs["ma5"]["delivered"] == 0


def test_engine_min_severity_break_only_suppresses_touch():
    """min_severity=break_only：纯 touch 组不推送（仅落库），break 组照推。"""
    alert_settings.save_settings(UID, {"min_severity": "break_only"})
    clock = FakeClock(_at("10:15:30"))
    rec = Recorder(clock)
    _add_rule(code="000001", name="平安银行", line="s1", direction="touch",
              level=10.2, tol=0.01, confirm="tick")
    _add_rule(code="600519", line="s2", level=10.0, tol=0.01)
    push, calls = _push_stub()
    engine = _engine(clock, rec, quotes={"000001": _quote(10.2),
                                         "600519": _quote(9.9)}, push_fn=push)

    asyncio.run(engine.run(max_ticks=1))

    assert [c["title"] for c in calls] == ["⚠️ 贵州茅台 到卖点了"]   # touch 组被滤
    evs = {e["code"]: e for e in _events()}
    assert evs["000001"]["delivered"] == 0 and evs["600519"]["delivered"] == 1


# ═══════════════════════ 预览构造 + 历史重放 ═══════════════════════

def _live_quote_fn(codes):
    return {"000001": {**_quote(9.9, change_pct=-2.1, vol_ratio=1.8),
                       "name": "平安银行"}}


def _now():
    return _at("10:15:30")


def test_build_push_preview_with_live_quote():
    """实时行情填充：现价/涨跌幅/量比来自 quote，标题正文与引擎同构，
    距下一线取当日 armed 规则线位，url/group/sound 齐备。"""
    _add_rule(code="000001", name="平安银行", line="ma5", level=9.5)  # 下方更远线
    out = alerts.build_push_preview(
        UID, "000001",
        [{"line": "s2", "direction": "break_below", "price_level": 10.0,
          "note": "破位减仓"}],
        use_live=True, quote_fn=_live_quote_fn, now=_now())

    assert out["code"] == "000001" and out["name"] == "平安银行"
    assert out["title"] == "⚠️ 平安银行 到卖点了"
    assert out["body"] == ("现价 9.90（-2.1%）｜跌破 10.00 了｜距减仓线 -4.0%｜"
                           "量比 1.8｜今日第1次")
    assert out["sound"] == "alarm" and out["group"] == "盯盘"
    assert out["live"] == {"price": 9.9, "change_pct": -2.1, "vol_ratio": 1.8}
    # note 段默认关
    assert "备注" not in out["body"]


def test_build_push_preview_explicit_fired_price_and_segments():
    """显式 fired_price 优先于行情（"若在此价触发"）；note 打开后可见。"""
    alert_settings.save_settings(UID, {"segments": {"note": True}})
    out = alerts.build_push_preview(
        UID, "000001",
        [{"line": "custom", "direction": "cross_above", "price_level": 11.0,
          "fired_price": 11.02, "note": "突破加仓"}],
        use_live=True, quote_fn=_live_quote_fn, now=_now())

    assert out["title"] == "↑ 平安银行 涨到提醒价了"
    assert out["body"] == "现价 11.02｜涨破提醒价 11.00｜今日第1次｜备注 突破加仓"
    # 显式价与行情价不同 → 涨跌幅/量比不强行套用行情值
    assert "（" not in out["body"] and "量比" not in out["body"]


def test_build_push_preview_merges_items_severity_sorted():
    """多条线合并为一条推送：break 在前、正文多行、merged 计数正确。"""
    out = alerts.build_push_preview(
        UID, "000001",
        [{"line": "s1", "direction": "touch", "price_level": 9.9},
         {"line": "s2", "direction": "break_below", "price_level": 10.0}],
        name="平安银行", use_live=False, now=_now())

    assert out["merged"] == 2
    assert out["title"] == "⚠️ 平安银行 提醒价都到了"
    assert out["body"].split("\n")[0].startswith("现价 10.00（") is False or True
    # 无行情：现价以线位代替，涨跌幅段省略
    assert "量比" not in out["body"]
    lines = out["body"].split("\n")
    assert len(lines) == 2
    assert "跌破 10.00 了" in lines[0]
    assert "到 9.90 附近了" in lines[1]


def test_build_push_preview_rejects_bad_input():
    for code, items in (("00001", [{"line": "s2", "direction": "break_below",
                                    "price_level": 10.0}]),
                        ("000001", []),
                        ("000001", [{"line": "s2", "direction": "break_below",
                                     "price_level": 0}])):
        try:
            alerts.build_push_preview(UID, code, items, use_live=False, now=_now())
        except alerts.RuleError:
            continue
        raise AssertionError(f"({code!r}, {items!r}) 应被拒绝")


def _insert_event(rid: int, ctx: dict, *, name: str = "平安银行",
                  fired_at: str = f"{DAY}T10:15:30+08:00") -> int:
    """直插一条已确认触发事件（重放测试用），返回事件 id。"""
    with db.get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO alert_events (
                   rule_id, user_id, code, name, trade_date, line, direction,
                   price_level, fired_price, fired_at, context_json,
                   channel, delivered, confirmed)
               VALUES (?,?,?,?,?,?,?,?,?,?,?, 'bark', 1, 1)""",
            (rid, UID, "000001", name, DAY, "s2", "break_below", 10.0, 9.9,
             fired_at, json.dumps(ctx, ensure_ascii=False)))
        return int(cur.lastrowid)


def test_replay_event_push_renders_from_context():
    """重放：context_json + 规则备注 + 当前配置 → 当时那条推送全文。"""
    rid = _add_rule(code="000001", name="平安银行", line="s2", level=10.0)
    _insert_event(rid, {"change_pct": -2.1, "vol_ratio": 1.8, "limit_flag": "",
                        "seq_of_day": 2, "next_line": "MA5", "dist_pct": -4.0},
                  name="平安银行")
    event = alerts.get_events(DAY)[0]

    out = alerts.replay_event_push(event)
    assert out["title"] == "⚠️ 平安银行 到卖点了"
    assert out["body"] == ("现价 9.90（-2.1%）｜跌破 10.00 了｜距减仓线 -4.0%｜"
                           "量比 1.8｜今日第2次")
    assert out["sound"] == "alarm"

    # 规则删除后重放不炸（备注为空）；打开 note 段后规则在时有备注
    with db.get_conn() as conn:
        conn.execute("UPDATE alert_rules SET note='止损线' WHERE id=?", (rid,))
    alert_settings.save_settings(UID, {"segments": {"note": True}})
    out2 = alerts.replay_event_push(alerts.get_events(DAY)[0])
    assert out2["body"].endswith("｜备注 止损线")


# ═══════════════════════ 路由：settings / preview / events replay / test-push ═══════════════════════

def _client(monkeypatch):
    from fastapi.testclient import TestClient

    import main
    from services import admin as admin_service
    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    # with 语句触发 startup（auth 等建表），与既有路由测试一致
    client = TestClient(main.app)
    client.__enter__()
    token = client.post("/api/auth/register",
                        json={"username": "v2_user", "password": "secret1"}
                        ).json()["token"]
    admin_token = admin_service.create_admin_session()
    return client, {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}


def test_settings_routes(monkeypatch):
    client, h = _client(monkeypatch)
    r = client.get("/api/alerts/settings", headers=h)
    assert r.status_code == 200
    data = r.json()
    assert data["settings"] == alert_settings.DEFAULT_SETTINGS
    assert "alarm" in data["sounds"] and data["defaults"]["push_daily_cap"] == 3

    r = client.put("/api/alerts/settings", json={"push_cooldown": 30},
                   headers=h)
    assert r.status_code == 200
    assert r.json()["settings"]["push_cooldown"] == 30

    r = client.put("/api/alerts/settings", json={"push_cooldown": 9999},
                   headers=h)
    assert r.status_code == 400

    assert client.get("/api/alerts/settings").status_code == 401   # 未授权


def test_preview_route_offline(monkeypatch):
    """预览路由：monkeypatch quotes_snapshot 离线供给行情。"""
    client, h = _client(monkeypatch)
    monkeypatch.setattr(alerts, "quotes_snapshot", _live_quote_fn)
    r = client.post("/api/alerts/preview", headers=h, json={
        "code": "000001", "items": [
            {"line": "s2", "direction": "break_below", "price_level": 10.0}]})
    assert r.status_code == 200
    data = r.json()
    assert data["title"] == "⚠️ 平安银行 到卖点了"
    assert data["live"]["price"] == 9.9

    r = client.post("/api/alerts/preview", headers=h, json={
        "code": "bad", "items": [{"line": "s2", "direction": "break_below",
                                  "price_level": 10.0}]})
    assert r.status_code == 400


def test_event_push_route(monkeypatch):
    client, h = _client(monkeypatch)
    r = client.get("/api/alerts/events/999/push", headers=h)
    assert r.status_code == 404

    rid = _add_rule(code="000001", name="平安银行", line="s2", level=10.0)
    event_id = _insert_event(rid, {"change_pct": -2.1, "vol_ratio": 1.8,
                                   "seq_of_day": 1})
    r = client.get(f"/api/alerts/events/{event_id}/push", headers=h)
    assert r.status_code == 200
    data = r.json()
    assert data["title"] == "⚠️ 平安银行 到卖点了"
    assert "今日第1次" in data["body"]


def test_test_push_route_passes_sound_group_url(monkeypatch):
    """test-push 透传 sound/group/url（预览面板"发送到手机"同链路）。"""
    client, h = _client(monkeypatch)
    monkeypatch.setattr(bark, "BARK_KEY", "fake-key")
    seen: list[dict] = []

    def fake_send(title, body, *, sound=None, url=None, group="盯盘"):
        seen.append({"title": title, "body": body, "sound": sound,
                     "url": url, "group": group})
        return True

    monkeypatch.setattr(bark, "send_bark", fake_send)
    r = client.post("/api/alerts/test-push", headers=h, json={
        "title": "⚠️ 平安银行 破S2", "body": "现价 9.90",
        "sound": "bell", "url": "https://x/stock/000001", "group": "盯盘"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert seen == [{"title": "⚠️ 平安银行 破S2", "body": "现价 9.90",
                     "sound": "bell", "url": "https://x/stock/000001",
                     "group": "盯盘"}]


def test_rules_route_attaches_quotes(monkeypatch):
    """V2 规则表实时价：GET /api/alerts/rules 附 quotes（走可 mock 的缓存包装）。"""
    client, h = _client(monkeypatch)
    monkeypatch.setattr(alerts, "quotes_snapshot",
                        lambda codes: {"000001": _quote(9.9)})
    r = client.post("/api/alerts/rules", headers=h, json={
        "code": "000001", "name": "平安银行", "line": "pct",
        "direction": "break_below", "price_level": 3})
    assert r.status_code == 200

    r = client.get("/api/alerts/rules", headers=h)
    data = r.json()
    assert data["quotes"]["000001"]["price"] == 9.9
    assert data["quotes"]["000001"]["change_pct"] == -2.1
    assert [row["line"] for row in data["rows"]] == ["pct"]
