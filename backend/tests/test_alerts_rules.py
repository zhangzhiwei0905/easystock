"""盯盘 M1 单测：journal 观察池解析、同步全量替换、缺失路径与只读查询/路由。

行情与文件系统全部走 tmp_path fixture，不访问外网；DB 用 conftest 的临时库。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from services import alerts, db


def _write_journal(root: Path, name: str, data: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


# 真实 journal 结构（A股日报/journal/2026-11-05.json 摘录）：
# 买入区间是中文字符串、高开不追阈值带 %、s1/s2/ma5 是 float、code 无交易所前缀。
REAL_POOL = [
    {
        "code": "002578",
        "name": "闽发铝业",
        "方向": "有色+液冷铝材+机器人",
        "入选理由": "9天5板主板最高标",
        "次日观察条件": "6板晋级且封单维持2亿以上",
        "高开不追阈值": "4%",
        "支撑位": {"s1": 7.05, "s2": 6.88, "ma5": 6.3, "买入区间": "7.05至7.60"},
        "失效条件": "封单<1亿或放量炸板",
        "风险等级": "高",
    },
    {
        "code": "603381",
        "name": "永臻股份",
        "方向": "光伏设备",
        "高开不追阈值": "5%",
        "支撑位": {"s1": 15.55, "s2": 15.02, "ma5": 13.95, "买入区间": "15.02至15.55"},
    },
]

# 脏数据：code 非 6 位 / 买入区间非数字 / 缺支撑位 / 整行不是对象。
# 逐行跳过记日志，不中断整体；好票的好线位仍要产出。
DIRTY_POOL = [
    {"code": "abc123", "name": "代码脏", "支撑位": {"s1": 1.0}},
    {"code": "000001", "name": "区间脏", "高开不追阈值": "很多",
     "支撑位": {"s1": 10.0, "买入区间": "十元至十一元"}},
    {"code": "600519", "name": "无线位"},
    "不是对象",
]


def test_parse_real_journal_structure(tmp_path):
    jp = tmp_path / "2026-11-05.json"
    _write_journal(tmp_path, "2026-11-05.json", {"观察池": REAL_POOL + DIRTY_POOL})

    drafts = alerts.parse_journal_pool(jp)

    # 闽发铝业/永臻股份各 5 条（s1+s2+ma5+买入下沿+买入上沿）+ 平安银行仅 s1
    assert len(drafts) == 11
    by_key = {(d.code, d.line, d.direction): d for d in drafts}

    s2 = by_key[("002578", "s2", "break_below")]
    assert s2.price_level == 6.88 and s2.confirm == "tick"
    s1 = by_key[("002578", "s1", "touch")]
    assert s1.price_level == 7.05 and s1.confirm == "minute"
    ma5 = by_key[("002578", "ma5", "break_below")]
    assert ma5.price_level == 6.3 and ma5.confirm == "tick"

    # 买入区间字符串 → 下沿 touch / 上沿 cross_above 两条
    lo = by_key[("002578", "buy_zone", "touch")]
    assert lo.price_level == 7.05 and lo.confirm == "minute"
    assert "买入区间下沿" in lo.note
    hi = by_key[("002578", "buy_zone", "cross_above")]
    assert hi.price_level == 7.60 and hi.confirm == "minute"
    assert "买入区间上沿" in hi.note

    # 高开不追阈值 "4%" 去百分号进 note
    assert "高开不追4%" in s2.note
    # "高开不追阈值": "很多" 解析不了 → note 不含该字段，但 s1 线位仍保留
    dirty_s1 = by_key[("000001", "s1", "touch")]
    assert dirty_s1.price_level == 10.0
    assert "高开不追" not in dirty_s1.note
    # 脏行不产出：600519 缺支撑位、abc123 代码非法、字符串行跳过
    assert not [d for d in drafts if d.code in ("600519", "123")]


def test_parse_buy_zone_edge_cases(tmp_path):
    jp = tmp_path / "edge.json"
    pool = [
        # 下沿大于上沿 → 对调
        {"code": "300750", "name": "宁德时代", "支撑位": {"买入区间": "15.55至15.02"}},
        # 非数字区间 → 整线跳过，s2 保留
        {"code": "601318", "name": "平安银行",
         "支撑位": {"s2": 10.0, "买入区间": "10至"}},
    ]
    _write_journal(tmp_path, "edge.json", {"观察池": pool})

    drafts = alerts.parse_journal_pool(jp)

    lo = next(d for d in drafts if d.code == "300750" and d.direction == "touch")
    hi = next(d for d in drafts if d.code == "300750" and d.direction == "cross_above")
    assert lo.price_level == 15.02 and hi.price_level == 15.55
    invalid_zone = [d for d in drafts if d.code == "601318"]
    assert len(invalid_zone) == 1
    assert (invalid_zone[0].line, invalid_zone[0].price_level) == ("s2", 10.0)


def _insert_manual_rule(trade_date: str, code: str = "600519", name: str = "贵州茅台",
                        user_id: int = 1) -> None:
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO alert_rules (user_id, code, name, source, line, direction,
                   price_level, tolerance, confirm, trade_date, status, note, created_at)
               VALUES (?, ?, ?, 'manual', 'custom', 'break_below', 1500.0, 0.005,
                       'tick', ?, 'armed', '手动规则', datetime('now'))""",
            (user_id, code, name, trade_date))


def _daily_bar_fn(code: str, *_):
    if code == "002578":
        return {"open": 7.05, "low": 6.88, "close": 7.2}
    if code == "603381":
        return {"open": 15.55, "low": 15.02, "close": 15.4}
    return {}


def test_sync_full_replace_drops_removed_stock_and_keeps_manual(tmp_path):
    jdir = tmp_path / "journal"
    _write_journal(jdir, "2026-11-04.json", {"观察池": REAL_POOL})

    first = alerts.sync_journal_rules(
        "2026-11-05", journal_dir=jdir, daily_bar_fn=_daily_bar_fn)
    assert first["ok"] is True and first["inserted"] == 10
    assert first["journal"] == "2026-11-04.json"

    _insert_manual_rule("2026-11-06")

    # 观察池移出 603381：新 journal（11-05）只剩闽发铝业；
    # 11-06 的早报 journal 必须被排除（只认 {date}.json 收盘 journal）。
    _write_journal(jdir, "2026-11-05.json", {"观察池": [REAL_POOL[0]]})
    _write_journal(jdir, "2026-11-06-morning.json", {"观察池": [REAL_POOL[1]]})

    second = alerts.sync_journal_rules(
        "2026-11-06", journal_dir=jdir, daily_bar_fn=_daily_bar_fn)
    assert second["ok"] is True
    assert second["journal"] == "2026-11-05.json"
    assert second["inserted"] == 5

    rules = alerts.get_rules("2026-11-06")
    # 603381 规则消失；002578 5 条；manual 规则原样保留
    assert {r["code"] for r in rules} == {"002578", "600519"}
    assert len([r for r in rules if r["code"] == "002578"]) == 5
    manual = [r for r in rules if r["code"] == "600519"]
    assert len(manual) == 1 and manual[0]["source"] == "manual"
    assert manual[0]["line"] == "custom" and manual[0]["status"] == "armed"
    # 其余同步后的 journal 规则字段完整
    jr = next(r for r in rules if r["code"] == "002578" and r["line"] == "s2")
    assert jr["direction"] == "break_below" and jr["confirm"] == "tick"
    assert jr["tolerance"] == 0.0025 and jr["status"] == "armed"
    assert jr["trade_date"] == "2026-11-06"


def test_zone_lower_notifies_only_when_separated_from_s1():
    """下沿单独提醒的判定：没有 S1，或下沿与 S1 的容差带不重叠。"""
    # 11-20 日报冰山冷热：S1=10.71、下沿=MA5=11.53，会响的买点原本比整个区间低 7%
    assert alerts._zone_lower_notifies(10.71, 11.53) is True
    # 没有 S1 的成员：下沿就是唯一买点线
    assert alerts._zone_lower_notifies(None, 11.53) is True
    # 中京电子：S1 与下沿重合 → 只由 S1 提醒
    assert alerts._zone_lower_notifies(12.48, 12.48) is False
    # 相邻但容差带重叠 → 同一价位不响两次
    assert alerts._zone_lower_notifies(12.52, 12.53) is False
    # 下沿低于 S1（线位退化、上下沿被交换）→ 交给 S1
    assert alerts._zone_lower_notifies(12.0, 10.78) is False


def test_sync_journal_notifies_zone_lower_when_it_sits_above_s1(tmp_path):
    jdir = tmp_path / "journal"
    _write_journal(jdir, "2026-11-20.json", {"观察池": [
        # MA5 高于 S1：区间整体在 S1 上方，下沿必须会响
        {"code": "000530", "name": "冰山冷热", "高开不追阈值": "5%",
         "支撑位": {"s1": 10.71, "s2": 10.71, "ma5": 11.53,
                    "买入区间": "11.53至12.06"}},
        # S1 与下沿重合：维持现状，当日只有 S1 一条会响的买点线
        {"code": "002579", "name": "中京电子", "高开不追阈值": "5%",
         "支撑位": {"s1": 12.48, "s2": 12.48, "ma5": 11.7,
                    "买入区间": "12.48至13.11"}},
    ]})
    bars = {"000530": {"open": 10.71, "low": 10.71},
            "002579": {"open": 12.48, "low": 12.48}}

    result = alerts.sync_journal_rules(
        "2026-11-23", journal_dir=jdir, daily_bar_fn=lambda code, *_: bars[code])

    assert result["ok"] is True and result["invalid"] == 0
    rules = {(r["code"], r["line"], r["direction"]): r
             for r in alerts.get_rules("2026-11-23")}

    lo = rules[("000530", "buy_zone", "touch")]
    assert (lo["notify"], lo["confirm"], lo["confirm_bars"]) == (1, "minute", 2)
    assert (lo["price_level"], lo["tolerance"]) == (11.53, 0.0025)
    assert "买入区间下沿" in lo["note"]
    # 上沿始终静默；S1 与 S2 重合时只保留 S2 这条“今天别碰”线
    assert rules[("000530", "buy_zone", "cross_above")]["notify"] == 0
    s1 = rules[("000530", "s1", "touch")]
    assert (s1["notify"], s1["confirm_bars"]) == (0, 2)
    assert rules[("000530", "s2", "break_below")]["notify"] == 1

    # 中京电子：买点价、S1、S2 完全重合，不再重复喊“买点”
    assert rules[("002579", "buy_zone", "touch")]["notify"] == 0
    assert rules[("002579", "s1", "touch")]["notify"] == 0
    assert rules[("002579", "s2", "break_below")]["notify"] == 1


def test_sync_journal_missing_returns_result_and_keeps_manual(tmp_path, caplog):
    # journal 目录不存在 → 不写库、返回明确结果，manual 规则不受影响
    result = alerts.sync_journal_rules("2026-11-05", journal_dir=tmp_path / "nope")
    assert result == {"ok": False, "reason": "journal_missing", "trade_date": "2026-11-05",
                      "journal": None, "inserted": 0}
    assert alerts.get_rules("2026-11-05") == []

    _insert_manual_rule("2026-11-05")
    with caplog.at_level(logging.WARNING, logger="services.alerts"):
        again = alerts.sync_journal_rules("2026-11-05", journal_dir=tmp_path / "nope")
    assert again["ok"] is False
    assert any(rec.levelno == logging.WARNING for rec in caplog.records)
    rules = alerts.get_rules("2026-11-05")
    assert len(rules) == 1 and rules[0]["source"] == "manual"


def test_sync_empty_pool_does_not_reuse_old_lines(tmp_path, caplog):
    jdir = tmp_path / "journal"
    _write_journal(jdir, "2026-11-04.json", {"观察池": REAL_POOL})
    assert alerts.sync_journal_rules(
        "2026-11-05", journal_dir=jdir,
        daily_bar_fn=_daily_bar_fn)["inserted"] == 10

    # 观察池清空：S1/S2 是 T 日水位对 T+1 的语义，绝不沿用 → 警告 + 明确结果
    _write_journal(jdir, "2026-11-04.json", {"观察池": []})
    with caplog.at_level(logging.WARNING, logger="services.alerts"):
        result = alerts.sync_journal_rules("2026-11-05", journal_dir=jdir)
    assert result["ok"] is False and result["reason"] == "pool_empty"
    assert any("仅手动规则生效" in rec.message for rec in caplog.records)


def test_get_rules_and_events_queries(tmp_path):
    jdir = tmp_path / "journal"
    _write_journal(jdir, "2026-11-04.json", {"观察池": REAL_POOL})
    alerts.sync_journal_rules(
        "2026-11-05", journal_dir=jdir, daily_bar_fn=_daily_bar_fn)

    # user_id 过滤：uid=1 看 journal 规则；uid=2 此前无任何规则
    assert len(alerts.get_rules("2026-11-05")) == 10
    assert len(alerts.get_rules("2026-11-05", user_id=1)) == 10
    assert len(alerts.get_rules("2026-11-05", user_id=2)) == 0
    assert alerts.get_rules("2026-11-04") == []

    # 排序：同股内 s1 → s2 → ma5 → buy_zone
    codes_lines = [(r["code"], r["line"]) for r in alerts.get_rules("2026-11-05")]
    head = codes_lines[:5]
    assert head == [("002578", "s1"), ("002578", "s2"), ("002578", "ma5"),
                    ("002578", "buy_zone"), ("002578", "buy_zone")]

    _insert_manual_rule("2026-11-05", code="000002", name="手动用户B", user_id=2)
    assert len(alerts.get_rules("2026-11-05", user_id=2)) == 1

    with db.get_conn() as conn:
        for code, name, line, fired_at, confirmed in (
            ("002578", "闽发铝业", "s2", "2026-11-05T10:31:20", 1),
            ("603381", "永臻股份", "s1", "2026-11-05T09:41:03", 1),
            ("603381", "永臻股份", "ma5", "2026-11-05T14:22:45", 0),
        ):
            conn.execute(
                """INSERT INTO alert_events (rule_id, user_id, code, name, trade_date,
                       line, direction, price_level, fired_price, fired_at, context_json,
                       channel, delivered, confirmed)
                   VALUES (1, 1, ?, ?, '2026-11-05', ?, 'break_below', 6.88, 6.80, ?,
                           '{"change_pct": -2.1}', 'bark', 0, ?)""",
                (code, name, line, fired_at, confirmed))

    events = alerts.get_events("2026-11-05")
    assert [e["fired_at"] for e in events] == [
        "2026-11-05T14:22:45", "2026-11-05T10:31:20", "2026-11-05T09:41:03"]
    only = alerts.get_events("2026-11-05", code="603381")
    assert len(only) == 2 and {e["line"] for e in only} == {"s1", "ma5"}
    assert only[0]["confirmed"] == 0  # 时间倒序：14:22 的未确认事件排最前
    assert alerts.get_events("2026-11-04") == []


def test_alerts_routes_readonly(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    jdir = tmp_path / "journal"
    _write_journal(jdir, "2026-11-04.json", {"观察池": REAL_POOL})
    alerts.sync_journal_rules(
        "2026-11-05", journal_dir=jdir, daily_bar_fn=_daily_bar_fn)

    import main
    from services import admin as admin_service
    # 屏蔽 .env 里的 PORTFOLIO_PASSWORD 播种 admin，保证注册用户即 uid=1
    # （与生产单用户一致，journal 规则固定同步到 uid=1）
    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    with TestClient(main.app) as c:
        token = c.post("/api/auth/register",
                       json={"username": "alerts_user", "password": "secret1"}
                       ).json()["token"]
        admin_token = admin_service.create_admin_session()
        h = {"Authorization": f"Bearer {token}", "X-Admin-Token": admin_token}

        r = c.get("/api/alerts/rules", params={"date": "2026-11-05"}, headers=h)
        assert r.status_code == 200
        assert r.json()["date"] == "2026-11-05"
        assert {row["code"] for row in r.json()["rows"]} == {"002578", "603381"}

        # 不带 date 默认今日（格式合法即可，行数随测试运行日与同步数据而定）
        r = c.get("/api/alerts/rules", headers=h)
        assert r.status_code == 200 and len(r.json()["date"]) == 10
        assert isinstance(r.json()["rows"], list)

        r = c.get("/api/alerts/events", params={"date": "2026-11-05", "code": "002578"},
                  headers=h)
        assert r.status_code == 200 and r.json()["rows"] == []

        # 日期非法 400；未授权 401
        assert c.get("/api/alerts/rules", params={"date": "2026/11/05"},
                     headers=h).status_code == 400
        assert c.get("/api/alerts/rules").status_code == 401


def test_latest_journal_prefers_hhmm_regeneration_same_day(tmp_path):
    """同日存在 {date}.json 与 {date}-HHMM.json（重生成副本）时取后缀更大者；
    跨日仍取更新日期；-morning 早报与非法名继续被忽略。日报配置 6b 规定
    journal 写入后不得修改、重生成加 -HHMM 另存，同步桥必须识别该形态。"""
    _write_journal(tmp_path, "2026-11-04.json", {"观察池": REAL_POOL})
    _write_journal(tmp_path, "2026-11-05.json", {"观察池": REAL_POOL})
    _write_journal(tmp_path, "2026-11-05-1945.json", {"观察池": REAL_POOL})
    _write_journal(tmp_path, "2026-11-05-0830.json", {"观察池": REAL_POOL})
    _write_journal(tmp_path, "2026-11-05-morning.json", {"观察池": REAL_POOL})
    _write_journal(tmp_path, "notes.txt", {})
    got = alerts._latest_journal_path(tmp_path)
    assert got is not None and got.name == "2026-11-05-1945.json"


def test_sync_uses_regenerated_journal_levels(tmp_path):
    """错误线位的原始 journal 与 -HHMM 修正副本并存时，同步以修正副本为准。"""
    fixed = json.loads(json.dumps(REAL_POOL))
    fixed[0]["支撑位"] = {"s1": 4.55, "s2": 4.55, "ma5": 3.8, "买入区间": "4.55至4.55"}
    _write_journal(tmp_path, "2026-11-05.json", {"观察池": REAL_POOL})
    _write_journal(tmp_path, "2026-11-05-2100.json", {"观察池": fixed})
    def fixed_bar_fn(code, *_):
        return {"open": 4.55, "low": 4.55, "close": 4.7} if code == "002578" else {
            "open": 15.55, "low": 15.02, "close": 15.4}

    res = alerts.sync_journal_rules(
        "2026-11-06", journal_dir=tmp_path, daily_bar_fn=fixed_bar_fn)
    assert res["reason"] == "synced"
    rules = alerts.get_rules("2026-11-06")
    s2 = [r for r in rules if r["code"] == "002578" and r["line"] == "s2"]
    assert len(s2) == 1 and s2[0]["price_level"] == 4.55
