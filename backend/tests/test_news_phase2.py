"""Phase 2 实时快讯离线测试：与我相关匹配、DeepSeek 速览缓存、Bark 持仓推送引擎。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import main
from services import auth as auth_service
from services import bark, deepseek, groups as groups_service, news, news_push, portfolio

_SHANGHAI = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def setup_phase2(monkeypatch):
    news.clear_news_cache()
    auth_service.init_all("")
    groups_service.init_db()
    news_push.init_db()
    monkeypatch.setattr(news_push, "_monitor_task", None)
    yield
    news.clear_news_cache()


def _create_user(username: str = "tester") -> tuple[int, dict[str, str]]:
    uid = auth_service.register(username, "secret123")
    token = auth_service.create_session(uid)
    return uid, {"Authorization": f"Bearer {token}"}


def _install_mock_feed(monkeypatch):
    now_ts = int(datetime(2026, 12, 3, 10, 0, 0, tzinfo=_SHANGHAI).timestamp())
    monkeypatch.setattr(astock_module := news.astock, "tencent_quote", lambda codes: {})
    assert astock_module is not None

    monkeypatch.setattr(
        news,
        "_FETCHERS",
        {
            "cls": lambda limit=50: (
                [
                    {
                        "id": "cls:101",
                        "source": "cls",
                        "source_label": "财联社",
                        "also_sources": [],
                        "title": "中际旭创发布800G硅光新品",
                        "summary": "出货节奏超预期，机构上调全年指引",
                        "published_at": "2026-12-03 09:58:00",
                        "timestamp": now_ts - 120,
                        "importance": "high",
                        "category": "a_stock",
                        "tags": ["光通信"],
                        "stocks": [{"code": "300308", "name": "中际旭创"}],
                        "url": "https://cls.cn/detail/101",
                    },
                    {
                        "id": "cls:102",
                        "source": "cls",
                        "source_label": "财联社",
                        "also_sources": [],
                        "title": "紫金矿业海外铜矿顺利投产",
                        "summary": "紫金矿业披露非洲项目按期达产，正文未挂stockList",
                        "published_at": "2026-12-03 09:50:00",
                        "timestamp": now_ts - 600,
                        "importance": "normal",
                        "category": "a_stock",
                        "tags": ["有色金属"],
                        "stocks": [],
                        "url": "https://cls.cn/detail/102",
                    },
                ],
                True,
                None,
            ),
            "eastmoney": lambda limit=50: (
                [
                    {
                        "id": "eastmoney:201",
                        "source": "eastmoney",
                        "source_label": "东方财富",
                        "also_sources": [],
                        "title": "宁德时代宣布新一代超充电池量产",
                        "summary": "快充技术迎来新突破",
                        "published_at": "2026-12-03 09:45:00",
                        "timestamp": now_ts - 900,
                        "importance": "high",
                        "category": "a_stock",
                        "tags": [],
                        "stocks": [{"code": "300750", "name": "宁德时代"}],
                        "url": "",
                    },
                    {
                        "id": "eastmoney:202",
                        "source": "eastmoney",
                        "source_label": "东方财富",
                        "also_sources": [],
                        "title": "已清仓标的的测试快讯",
                        "summary": "贵州茅台发布季度经营数据",
                        "published_at": "2026-12-03 09:40:00",
                        "timestamp": now_ts - 1200,
                        "importance": "high",
                        "category": "a_stock",
                        "tags": [],
                        "stocks": [{"code": "600519", "name": "贵州茅台"}],
                        "url": "",
                    },
                ],
                True,
                None,
            ),
            "wallstreetcn": lambda limit=50: (
                [
                    {
                        "id": "wallstreetcn:301",
                        "source": "wallstreetcn",
                        "source_label": "华尔街见闻",
                        "also_sources": [],
                        "title": "",
                        "summary": "美联储会议纪要显示通胀进展缓慢",
                        "published_at": "2026-12-03 09:30:00",
                        "timestamp": now_ts - 1800,
                        "importance": "high",
                        "category": "macro",
                        "tags": ["宏观"],
                        "stocks": [],
                        "url": "",
                    }
                ],
                True,
                None,
            ),
        },
    )


def test_mine_only_matching_by_code_and_text_and_relations(monkeypatch):
    _install_mock_feed(monkeypatch)
    uid, headers = _create_user("alice")

    # 持仓：300308（在仓）+ 600519（已清仓 shares=0，不应命中）
    portfolio.add_holding(uid, "300308", 120.0, 100, name="中际旭创")
    portfolio.add_holding(uid, "600519", 1500.0, 0, name="贵州茅台")

    # 明日关注（保留分组）：300308 与 601899 紫金矿业
    reserved_gid = groups_service.ensure_reserved_group(uid)
    groups_service.add_stock(uid, reserved_gid, "300308", "中际旭创")
    groups_service.add_stock(uid, reserved_gid, "601899", "紫金矿业")

    # 普通自选分组：300750 宁德时代
    custom_gid = groups_service.create_group(uid, "新能源")
    groups_service.add_stock(uid, custom_gid, "300750", "宁德时代")

    client = TestClient(main.app)

    # 未登录请求 mine_only 返回 401
    assert client.get("/api/news/feed?mine_only=true").status_code == 401

    # 未登录请求普通 feed，mine_summary.logged_in = False
    r_anon = client.get("/api/news/feed")
    assert r_anon.status_code == 200
    assert r_anon.json()["mine_summary"]["logged_in"] is False

    # 登录后请求全部 feed：附带 mine_summary 与单条 matched_mine
    r_all = client.get("/api/news/feed", headers=headers)
    assert r_all.status_code == 200
    d_all = r_all.json()
    assert d_all["mine_summary"]["logged_in"] is True
    assert d_all["mine_summary"]["tracked_count"] == 3
    assert d_all["mine_summary"]["matched_count"] == 3
    assert d_all["mine_summary"]["holding_matched_count"] == 1

    # 登录后请求 mine_only=true：仅返回命中 3 条（排除清仓的 600519 和无关联的宏观快讯）
    r_mine = client.get("/api/news/feed?mine_only=true", headers=headers)
    assert r_mine.status_code == 200
    mine_items = r_mine.json()["items"]
    assert [it["id"] for it in mine_items] == ["cls:101", "cls:102", "eastmoney:201"]

    # 300308 同时在持仓和明日关注：关系按「持仓」优先排序
    assert mine_items[0]["matched_mine"] == [
        {"code": "300308", "name": "中际旭创", "relations": ["持仓", "明日关注"]}
    ]
    # cls:102 正文仅含"紫金矿业"无 stockList，通过正文文本命中
    assert mine_items[1]["matched_mine"] == [
        {"code": "601899", "name": "紫金矿业", "relations": ["明日关注"]}
    ]
    # eastmoney:201 命中自选股
    assert mine_items[2]["matched_mine"] == [
        {"code": "300750", "name": "宁德时代", "relations": ["自选"]}
    ]


def test_ai_digest_caching_and_error_handling(monkeypatch):
    _install_mock_feed(monkeypatch)
    uid, headers = _create_user("bob")
    portfolio.add_holding(uid, "300308", 120.0, 100, name="中际旭创")

    calls = {"n": 0, "fail": False}

    def fake_news_digest(news_lines: str, focus_hint: str = "") -> str:
        calls["n"] += 1
        if calls["fail"]:
            raise deepseek.DeepSeekError("upstream busy")
        return f"## 核心主线与催化\n- 模拟速览 #{calls['n']}（focus={bool(focus_hint)}）"

    monkeypatch.setattr(deepseek, "news_digest", fake_news_digest)
    client = TestClient(main.app)

    # 非法 scope 400；未登录 mine 401
    assert client.post("/api/news/ai-digest", json={"scope": "bad"}).status_code == 400
    assert client.post("/api/news/ai-digest", json={"scope": "mine"}).status_code == 401

    # 首次调用：生成并缓存
    r1 = client.post("/api/news/ai-digest", json={"scope": "all"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["cached"] is False
    assert calls["n"] == 1

    # 二次调用：命中 30 分钟缓存，不再调用 DeepSeek
    r2 = client.post("/api/news/ai-digest", json={"scope": "all"})
    assert r2.status_code == 200
    assert r2.json()["cached"] is True
    assert calls["n"] == 1

    # DeepSeek 失败时不写缓存，返回 ok=False
    calls["fail"] = True
    r_err = client.post("/api/news/ai-digest", json={"scope": "mine"}, headers=headers)
    assert r_err.status_code == 200
    assert r_err.json()["ok"] is False
    assert "upstream busy" in r_err.json()["error"]

    # 恢复后立即成功且带 focus_hint
    calls["fail"] = False
    r_ok = client.post("/api/news/ai-digest", json={"scope": "mine"}, headers=headers)
    assert r_ok.status_code == 200
    assert r_ok.json()["ok"] is True
    assert "focus=True" in r_ok.json()["digest"]


def test_news_push_settings_routes_and_validation(monkeypatch):
    from services import admin as admin_service

    _, user_headers = _create_user("carol")
    admin_headers = {"X-Admin-Token": admin_service.create_admin_session()}
    client = TestClient(main.app)

    # 未登录或普通用户均 401
    assert client.get("/api/news/push/settings").status_code == 401
    assert client.get("/api/news/push/settings", headers=user_headers).status_code == 401
    assert client.post("/api/news/push/test", headers=user_headers).status_code == 401

    # 管理员默认配置
    r_get = client.get("/api/news/push/settings", headers=admin_headers)
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["settings"] == {
        "enabled": False,
        "scope": "holdings",
        "important_only": True,
        "daily_cap": 10,
        "sound": "newsflash",
    }

    # 合法更新
    r_put = client.put(
        "/api/news/push/settings",
        json={"enabled": True, "scope": "all_tracked", "daily_cap": 15, "sound": "bell"},
        headers=admin_headers,
    )
    assert r_put.status_code == 200
    assert r_put.json()["settings"]["enabled"] is True
    assert r_put.json()["settings"]["scope"] == "all_tracked"
    assert r_put.json()["settings"]["daily_cap"] == 15
    assert r_put.json()["settings"]["sound"] == "bell"

    # 非法参数 400
    assert client.put("/api/news/push/settings", json={"scope": "invalid"}, headers=admin_headers).status_code == 400
    assert client.put("/api/news/push/settings", json={"daily_cap": 99}, headers=admin_headers).status_code == 400
    assert client.put("/api/news/push/settings", json={"sound": "bad_sound"}, headers=admin_headers).status_code == 400

    # 测试推送（模拟 BARK_KEY 已配置与 send_bark）
    monkeypatch.setattr(bark, "BARK_KEY", "dummy-key")
    sent: list[tuple] = []

    def fake_send_bark(title, body, **kwargs):
        sent.append((title, body, kwargs))
        return True

    monkeypatch.setattr(bark, "send_bark", fake_send_bark)
    r_test = client.post("/api/news/push/test", headers=admin_headers)
    assert r_test.status_code == 200
    assert r_test.json()["ok"] is True
    assert len(sent) == 1
    assert sent[0][2]["sound"] == "bell"


def test_news_push_engine_dedup_daily_cap_and_restart_safety(monkeypatch):
    uid, _ = _create_user("dave")
    portfolio.add_holding(uid, "300308", 120.0, 200, name="中际旭创")
    portfolio.add_holding(uid, "300750", 200.0, 100, name="宁德时代")

    fixed_now = datetime(2026, 12, 3, 10, 0, 0, tzinfo=_SHANGHAI)
    now_ts = int(fixed_now.timestamp())

    feed_calls = {"n": 0}
    pushed: list[tuple] = []
    push_should_succeed = {"ok": True}

    sample_items = [
        # 超过 30 分钟的旧新闻：不推送
        {
            "id": "cls:old",
            "source": "cls",
            "source_label": "财联社",
            "title": "中际旭创昨日旧闻",
            "summary": "昨日盘后消息",
            "timestamp": now_ts - 3600,
            "importance": "high",
            "stocks": [{"code": "300308", "name": "中际旭创"}],
        },
        # 有效持仓要闻 #1
        {
            "id": "cls:hit1",
            "source": "cls",
            "source_label": "财联社",
            "title": "中际旭创签约北美算力大单",
            "summary": "中际旭创签订年度供货协议",
            "timestamp": now_ts - 120,
            "importance": "high",
            "stocks": [{"code": "300308", "name": "中际旭创"}],
        },
        # 跨源同文本新闻（不同 source id，归一化文本相同）：应被 DB dedup_key 拦下
        {
            "id": "eastmoney:hit1_dup",
            "source": "eastmoney",
            "source_label": "东方财富",
            "title": "中际旭创签约北美算力大单",
            "summary": "东方财富转发同一新闻",
            "timestamp": now_ts - 100,
            "importance": "high",
            "stocks": [{"code": "300308", "name": "中际旭创"}],
        },
        # 普通级别新闻（important_only=True 时跳过）
        {
            "id": "cls:normal",
            "source": "cls",
            "source_label": "财联社",
            "title": "宁德时代常规行业论坛发言",
            "summary": "常规参会信息",
            "timestamp": now_ts - 80,
            "importance": "normal",
            "stocks": [{"code": "300750", "name": "宁德时代"}],
        },
        # 有效持仓要闻 #2（先模拟失败不计上限，再恢复验证 daily_cap=2）
        {
            "id": "cls:hit2",
            "source": "cls",
            "source_label": "财联社",
            "title": "宁德时代获欧洲车企定点",
            "summary": "宁德时代新增电池订单",
            "timestamp": now_ts - 60,
            "importance": "high",
            "stocks": [{"code": "300750", "name": "宁德时代"}],
        },
        # 有效持仓要闻 #3（达到 daily_cap=2 后应跳过）
        {
            "id": "cls:hit3",
            "source": "cls",
            "source_label": "财联社",
            "title": "中际旭创拟回购股份",
            "summary": "拟出资2亿元回购",
            "timestamp": now_ts - 30,
            "importance": "high",
            "stocks": [{"code": "300308", "name": "中际旭创"}],
        },
    ]

    def fake_feed(**kwargs):
        feed_calls["n"] += 1
        return {"items": list(sample_items)}

    def fake_push(title, body, **kwargs):
        if not push_should_succeed["ok"]:
            return False
        pushed.append((title, body, kwargs))
        return True

    async def noop_sleep(_):
        return None

    # 1. 用户未开启推送时：不拉取新闻，不推送
    engine1 = news_push.NewsPushEngine(
        now_fn=lambda: fixed_now,
        feed_fn=fake_feed,
        push_fn=fake_push,
        sleep_fn=noop_sleep,
    )
    asyncio.run(engine1.run(max_ticks=1))
    assert feed_calls["n"] == 0
    assert pushed == []

    # 2. 开启推送（daily_cap=2），先模拟前两条成功，第三条时推送失败测试不耗配额
    news_push.save_settings(uid, {"enabled": True, "scope": "holdings", "important_only": True, "daily_cap": 2})

    # 第一轮：hit1 成功（hit1_dup 被 dedup 拦截），在 hit2 前故意让 fake_push 返回 False
    call_counter = {"i": 0}

    def flaky_push(title, body, **kwargs):
        call_counter["i"] += 1
        if call_counter["i"] >= 2:
            return False
        pushed.append((title, body, kwargs))
        return True

    res1 = news_push.evaluate_and_push_once(
        now_fn=lambda: fixed_now,
        feed_fn=fake_feed,
        push_fn=flaky_push,
    )
    assert res1["pushed"] == 1
    assert len(pushed) == 1
    assert "中际旭创(300308)" in pushed[0][0]
    assert news_push.count_delivered_today(uid, "2026-12-03") == 1

    # 3. 模拟进程重启后新建 NewsPushEngine 实例，且网络恢复：
    #    - hit1 与 hit1_dup 仍不会重复推送（DB 落库去重）
    #    - hit2 上轮 delivered=0 未耗配额，本轮重试成功（累计 2 条达上限）
    #    - hit3 受 daily_cap=2 限制被跳过
    engine2 = news_push.NewsPushEngine(
        now_fn=lambda: fixed_now,
        feed_fn=fake_feed,
        push_fn=fake_push,
        sleep_fn=noop_sleep,
    )
    asyncio.run(engine2.run(max_ticks=1))
    assert len(pushed) == 2
    assert "宁德时代(300750)" in pushed[1][0]
    assert news_push.count_delivered_today(uid, "2026-12-03") == 2


def test_news_push_engine_only_notifies_bound_owner():
    uid1, _ = _create_user("owner_u")
    uid2, _ = _create_user("other_u")
    portfolio.add_holding(uid1, "300308", 120.0, 200, name="中际旭创")
    portfolio.add_holding(uid2, "300750", 200.0, 100, name="宁德时代")
    news_push.save_settings(uid1, {"enabled": True, "scope": "holdings", "important_only": True})
    news_push.save_settings(uid2, {"enabled": True, "scope": "holdings", "important_only": True})
    bark.save_channel_config({"owner_user_id": uid1, "news_push_enabled": True})

    fixed_now = datetime(2026, 12, 3, 10, 0, 0, tzinfo=_SHANGHAI)
    now_ts = int(fixed_now.timestamp())
    pushed: list[str] = []

    def fake_feed(source="all", limit=60):
        return {
            "items": [
                {
                    "id": "cls:1",
                    "source": "cls",
                    "source_label": "财联社",
                    "title": "中际旭创公告",
                    "summary": "中际旭创订单增长",
                    "timestamp": now_ts - 60,
                    "importance": "high",
                    "stocks": [{"code": "300308", "name": "中际旭创"}],
                },
                {
                    "id": "cls:2",
                    "source": "cls",
                    "source_label": "财联社",
                    "title": "宁德时代公告",
                    "summary": "宁德时代新品发布",
                    "timestamp": now_ts - 30,
                    "importance": "high",
                    "stocks": [{"code": "300750", "name": "宁德时代"}],
                },
            ]
        }

    res = news_push.evaluate_and_push_once(
        now_fn=lambda: fixed_now,
        feed_fn=fake_feed,
        push_fn=lambda title, body, **kw: pushed.append(title) or True,
    )
    assert res["users"] == 1
    assert res["pushed"] == 1
    assert len(pushed) == 1
    assert "300308" in pushed[0]
    assert news_push.count_delivered_today(uid2, "2026-12-03") == 0
