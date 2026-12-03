"""V1 公开发布新增能力离线单元测试：北交所前缀、ETF免印花税、统一搜索、Bark后台闭环与单账号隔离。"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import cache
import main
from services import alerts, astock, auth as auth_service, bark, fund as fund_service, portfolio

SH = ZoneInfo("Asia/Shanghai")


def test_bse_920_prefix_and_etf_stamp_duty():
    assert astock.get_prefix("920001") == "bj"
    assert astock.get_prefix("430047") == "bj"
    assert astock.get_prefix("830001") == "bj"
    assert astock.get_prefix("900901") == "sh"
    assert astock.get_prefix("513310") == "sh"
    assert astock.get_prefix("600519") == "sh"
    assert astock.get_prefix("000001") == "sz"

    # 场内 ETF 卖出免收万 5 印花税（4000 元成交仅收最低 5 元佣金，无印花税与过户费）
    etf_fee = portfolio.calc_fee("510300", 4.0, 1000, "sell")
    stock_fee = portfolio.calc_fee("600519", 4.0, 1000, "sell")
    assert etf_fee == 5.0
    assert stock_fee == 7.04


def test_unified_portfolio_search_disambiguates_exchange_and_otc_funds(monkeypatch):
    monkeypatch.setattr(
        astock,
        "search_instruments",
        lambda q, limit=8: [
            {"code": "510300", "name": "沪深300ETF", "pinyin": "hs300etf", "type": "ETF"},
            {"code": "161725", "name": "白酒基金LOF", "pinyin": "bjjj", "type": "LOF"},
            {"code": "920001", "name": "北交示例", "pinyin": "bjsl", "type": "GP-A"},
        ],
    )
    monkeypatch.setattr(
        fund_service,
        "search_funds",
        lambda q: [
            # 纯场内 ETF 同代码不重复出现在场外结果中
            {"code": "510300", "name": "华泰柏瑞沪深300ETF", "pinyin": "htbr", "fund_type": "指数型", "company": "华泰柏瑞", "nav": 4.12},
            # LOF 保留场外条目以便用户按金额或按股数二选一
            {"code": "161725", "name": "招商中证白酒指数(LOF)A", "pinyin": "zszzbj", "fund_type": "指数型", "company": "招商基金", "nav": 0.91},
            # 场外股票型/混合型基金
            {"code": "005827", "name": "易方达蓝筹精选混合", "pinyin": "yfdlcjx", "fund_type": "混合型", "company": "易方达基金", "nav": 1.85},
        ],
    )

    with TestClient(main.app) as client:
        resp = client.get("/api/portfolio/search", params={"q": "00"})
    assert resp.status_code == 200
    rows = resp.json()["results"]
    keys = [(r["asset_kind"], r["code"]) for r in rows]

    assert ("exchange", "510300") in keys
    assert ("otc_fund", "510300") not in keys
    assert ("exchange", "161725") in keys
    assert ("otc_fund", "161725") in keys
    assert ("exchange", "920001") in keys
    assert ("otc_fund", "005827") in keys

    otc_item = next(r for r in rows if r["code"] == "005827")
    assert otc_item["badge"] == "混合型"
    assert "易方达基金" in otc_item["sub_label"]
    assert otc_item["nav"] == 1.85


def test_public_portfolio_market_pulse(monkeypatch):
    cache.clear_cache()
    monkeypatch.setattr(
        astock,
        "tencent_index_quote",
        lambda symbols: {
            "000001": {"code": "000001", "name": "上证指数", "price": 3400.0, "change_pct": 0.8},
            "399001": {"code": "399001", "name": "深证成指", "price": 10800.0, "change_pct": 1.1},
        },
    )
    with TestClient(main.app) as client:
        resp = client.get("/api/portfolio/market-pulse")
    assert resp.status_code == 200
    assert [i["code"] for i in resp.json()["indices"]] == ["000001", "399001"]


def test_admin_bark_config_test_and_single_owner_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "admin-pass-123")
    monkeypatch.setattr(main, "PORTFOLIO_PASSWORD", "")
    monkeypatch.setattr(bark, "BARK_KEY", "")

    with TestClient(main.app) as client:
        # 注册两个普通前台用户
        r1 = client.post("/api/auth/register", json={"username": "admin_owner", "password": "secret1"})
        r2 = client.post("/api/auth/register", json={"username": "other_user", "password": "secret1"})
        assert r1.status_code == 200 and r2.status_code == 200
        uid1 = auth_service.verify_credentials("admin_owner", "secret1")
        uid2 = auth_service.verify_credentials("other_user", "secret1")
        assert uid1 and uid2

        portfolio.add_holding(uid1, "600519", 1500.0, 100, name="贵州茅台")
        portfolio.add_holding(uid2, "000001", 10.0, 100, name="平安银行")

        # 普通用户访问管理端 Bark 接口返回 401
        user_h = {"Authorization": f"Bearer {r2.json()['token']}"}
        assert client.get("/api/admin/bark/config", headers=user_h).status_code == 401

        admin_token = client.post("/api/admin/login", json={"password": "admin-pass-123"}).json()["token"]
        ah = {"Authorization": f"Bearer {admin_token}"}

        # 粘贴完整 URL，自动解析出 server_url 与 bark_key 并绑定 uid1
        put_resp = client.put(
            "/api/admin/bark/config",
            headers=ah,
            json={
                "channel": {
                    "bark_key": "https://bark.custom.io/mySecretKey99/",
                    "app_base_url": "https://notes.example.com/",
                    "owner_user_id": uid1,
                    "alerts_push_enabled": False,
                },
                "news_push": {
                    "enabled": True,
                    "scope": "all_tracked",
                    "daily_cap": 12,
                },
                "alert_push": {
                    "push_cooldown": 90,
                    "min_severity": "break_only",
                },
            },
        )
        assert put_resp.status_code == 200
        body = put_resp.json()
        assert body["channel"]["server_url"] == "https://bark.custom.io"
        assert body["channel"]["has_bark_key"] is True
        assert body["channel"]["bark_key_masked"] == "mySe****ey99"
        assert body["channel"]["key_source"] == "db"
        assert body["channel"]["app_base_url"] == "https://notes.example.com"
        assert body["channel"]["owner_user_id"] == uid1
        assert body["channel"]["alerts_push_enabled"] is False
        assert body["news_push"]["enabled"] is True
        assert body["news_push"]["daily_cap"] == 12
        assert body["alert_push"]["push_cooldown"] == 90
        assert body["alert_push"]["min_severity"] == "break_only"
        assert bark.stock_url("600519") == "https://notes.example.com/stock/600519"

        # 测试未保存临时 Key 推送
        captured: list[dict] = []

        class _DummyResp:
            status_code = 200

        def fake_get(url, params=None, timeout=None):
            captured.append({"url": url, "params": params})
            return _DummyResp()

        monkeypatch.setattr(bark.requests, "get", fake_get)
        test_resp = client.post(
            "/api/admin/bark/test",
            headers=ah,
            json={"bark_key": "https://temp.bark.dev/tempKey1/", "kind": "news", "sound": "bell"},
        )
        assert test_resp.status_code == 200
        assert test_resp.json()["ok"] is True
        assert captured[-1]["url"].startswith("https://temp.bark.dev/tempKey1/")
        assert captured[-1]["params"]["sound"] == "bell"

        # 验证 journal 同步与持仓同步严格只同步绑定账号 uid1，绝不写给 uid2
        jdir = tmp_path / "journal"
        jdir.mkdir()
        (jdir / "2026-12-02.json").write_text(
            json.dumps(
                {
                    "观察池": [
                        {
                            "code": "600519",
                            "name": "贵州茅台",
                            "支撑位": {"s1": 1500.0, "s2": 1480.0, "ma5": 1510.0, "买入区间": "1495-1505"},
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        alerts.sync_journal_rules(
            "2026-12-03",
            journal_dir=jdir,
            daily_bar_fn=lambda code, *_: {"open": 1500.0, "low": 1480.0, "close": 1505.0},
        )
        assert len(alerts.get_rules("2026-12-03", user_id=uid1)) > 0
        assert alerts.get_rules("2026-12-03", user_id=uid2) == []

        alerts.sync_holding_rules(
            "2026-12-03",
            kline_fn=lambda code: {
                "rows": [
                    {"time": f"2026-11-{10 + i:02d}", "open": "10", "high": "11", "low": "9.5", "close": "10.2"}
                    for i in range(10)
                ]
            },
        )
        assert any(r["source"] == "holding" and r["code"] == "600519" for r in alerts.get_rules("2026-12-03", user_id=uid1))
        assert alerts.get_rules("2026-12-03", user_id=uid2) == []

        # alerts_push_enabled=False 时，事件仍落库但不外呼推送
        now = datetime(2026, 12, 3, 10, 15, 0, tzinfo=SH)
        rule, _ = alerts.create_manual_rule(
            code="600519", name="贵州茅台", line="custom",
            direction="break_below", price_level=1550.0,
            trade_date="2026-12-03", user_id=uid1,
        )
        engine = alerts.MonitorEngine(
            now_fn=lambda: now,
            push_fn=lambda *a, **kw: captured.append({"unexpected": True}) or True,
        )
        before_calls = len(captured)
        engine._fire(rule, 1540.0, now, {"price": 1540.0, "change_pct": -1.2})
        import asyncio
        asyncio.run(engine._dispatch_pushes(now, "2026-12-03"))
        assert len(captured) == before_calls
        assert len(alerts.get_events("2026-12-03", code="600519", user_id=uid1)) == 1

        # 清空后台 Key 后恢复未配置
        clr_resp = client.put(
            "/api/admin/bark/config",
            headers=ah,
            json={"channel": {"clear_bark_key": True}},
        )
        assert clr_resp.status_code == 200
        assert clr_resp.json()["channel"]["has_bark_key"] is False
