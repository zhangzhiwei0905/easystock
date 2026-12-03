"""多源实时快讯服务与路由的离线单元测试。"""
from __future__ import annotations

import hashlib
import urllib.parse

import pytest
from fastapi.testclient import TestClient

import main
from services import astock, news


class _DummyResp:
    def __init__(self, status_code: int = 200, payload: dict | None = None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def reset_news_cache():
    news.clear_news_cache()
    yield
    news.clear_news_cache()


def test_eastmoney_global_news_uses_em_get_and_parses_fields(monkeypatch):
    called_urls: list[str] = []

    def fake_em_get(url, params=None, headers=None, timeout=15, **kwargs):
        called_urls.append(url)
        return _DummyResp(
            200,
            {
                "data": {
                    "sortEnd": "1796259951007988",
                    "fastNewsList": [
                        {
                            "code": "202612033946220885",
                            "title": "千方科技等成立科技公司 含AI及无人飞行器业务",
                            "summary": "【千方科技等成立科技公司 含AI及无人飞行器业务】四川宇视科技有限公司成立，含AI研发。",
                            "showTime": "2026-12-03 09:06:04",
                            "titleColor": 3,
                            "realSort": "1796259964020885",
                            "stockList": ["0.002373", "90.BK0800", "100.NDX"],
                        },
                        {
                            "code": "202612033946207988",
                            "title": "现货钯金价格下跌近3%",
                            "summary": "现货钯金价格下跌近3%，至每盎司933.40美元。",
                            "showTime": "2026-12-03 09:05:51",
                            "titleColor": 0,
                            "realSort": "1796259951007988",
                            "stockList": [],
                        },
                    ],
                }
            },
        )

    def forbid_raw_get(*args, **kwargs):
        raise AssertionError("eastmoney_global_news 必须经 em_get 请求，禁止直接调用 requests.get")

    monkeypatch.setattr(astock, "em_get", fake_em_get)
    monkeypatch.setattr(astock.requests, "get", forbid_raw_get)

    items, ok, err = news._fetch_eastmoney(limit=20)
    assert ok is True
    assert err is None
    assert called_urls == ["https://np-weblist.eastmoney.com/comm/web/getFastNewsList"]
    assert len(items) == 2

    first = items[0]
    assert first["id"] == "eastmoney:202612033946220885"
    assert first["importance"] == "high"
    assert first["summary"] == "四川宇视科技有限公司成立，含AI研发。"
    assert first["stocks"] == [{"code": "002373", "name": ""}]
    assert first["category"] == "a_stock"
    assert first["url"] == "https://finance.eastmoney.com/a/202612033946220885.html"

    second = items[1]
    assert second["importance"] == "normal"
    assert second["category"] == "global"


def test_cls_sign_and_parse_filters_ads_and_extracts_stocks(monkeypatch):
    sample_params = {
        "app": "CailianpressWeb",
        "category": "",
        "lastTime": "",
        "os": "web",
        "refresh_type": "1",
        "rn": "10",
        "sv": "8.4.6",
    }
    expected_qs = urllib.parse.urlencode(sorted(sample_params.items()))
    expected_sign = hashlib.md5(hashlib.sha1(expected_qs.encode()).hexdigest().encode()).hexdigest()
    assert news._cls_sign(sample_params) == expected_sign

    captured_params: dict = {}

    def fake_get(url, params=None, headers=None, timeout=6):
        assert url == "https://www.cls.cn/v1/roll/get_roll_list"
        captured_params.update(params or {})
        return _DummyResp(
            200,
            {
                "errno": 0,
                "data": {
                    "roll_data": [
                        {
                            "id": 1001,
                            "is_ad": 1,
                            "title": "广告位",
                            "content": "推广",
                            "ctime": 1796260000,
                        },
                        {
                            "id": 2551391,
                            "is_ad": 0,
                            "level": "B",
                            "bold": 0,
                            "title": "鸿蒙生态设备规模突破14.8亿",
                            "content": "<p>【鸿蒙生态设备规模突破14.8亿】华为授予集体大功连。</p>",
                            "ctime": 1796259976,
                            "author_extends": "sz301236@@软通动力##sh600728@@佳都科技",
                            "stock_list": [
                                {"StockID": "sz002261", "name": "拓维信息"},
                                {"StockID": "sz301236", "name": ""},
                            ],
                            "subjects": [
                                {"subject_name": "华为鸿蒙"},
                                {"subject_name": "人工智能"},
                                {"subject_name": "华为鸿蒙"},
                            ],
                        },
                    ]
                },
            },
        )

    monkeypatch.setattr(news.requests, "get", fake_get)

    items, ok, err = news._fetch_cls(limit=10)
    assert ok is True
    assert err is None
    assert "sign" in captured_params and len(captured_params["sign"]) == 32
    assert len(items) == 1

    item = items[0]
    assert item["id"] == "cls:2551391"
    assert item["importance"] == "high"
    assert item["summary"] == "华为授予集体大功连。"
    assert item["tags"] == ["华为鸿蒙", "人工智能"]
    assert item["category"] == "a_stock"
    assert {s["code"]: s["name"] for s in item["stocks"]} == {
        "002261": "拓维信息",
        "301236": "软通动力",
        "600728": "佳都科技",
    }
    assert item["url"] == "https://www.cls.cn/detail/2551391"


def test_wallstreetcn_parse(monkeypatch):
    def fake_get(url, params=None, headers=None, timeout=6):
        assert url == "https://api-one-wscn.awtmt.com/apiv1/content/lives"
        return _DummyResp(
            200,
            {
                "data": {
                    "items": [
                        {
                            "id": 3209723,
                            "title": "",
                            "content_text": "美联储官员表示维持利率不变以观察通胀路径。",
                            "display_time": 1796259788,
                            "score": 2,
                            "channels": ["global-channel", "macro-channel"],
                            "symbols": [
                                {"key": "600519.SS", "name": "贵州茅台"},
                                {"key": "US10Y.OTC", "name": "美债"},
                            ],
                            "tags": [{"name": "货币政策"}],
                            "uri": "https://wallstreetcn.com/livenews/3209723",
                        }
                    ]
                }
            },
        )

    monkeypatch.setattr(news.requests, "get", fake_get)
    items, ok, err = news._fetch_wallstreetcn(limit=10)
    assert ok is True
    assert err is None
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "wallstreetcn:3209723"
    assert item["importance"] == "high"
    assert item["stocks"] == [{"code": "600519", "name": "贵州茅台"}]
    assert item["tags"] == ["宏观", "货币政策"]
    assert item["category"] == "a_stock"  # 含关联 A 股代码


def test_source_failure_preserves_last_good_and_isolates_error(monkeypatch):
    cls_calls = {"n": 0}
    clock = {"now": 1000.0}
    monkeypatch.setattr(news.time, "time", lambda: clock["now"])
    monkeypatch.setattr(astock, "tencent_quote", lambda codes: {})

    def fake_cls(limit=50):
        cls_calls["n"] += 1
        if cls_calls["n"] == 1:
            return (
                [{
                    "id": "cls:1",
                    "source": "cls",
                    "source_label": "财联社",
                    "also_sources": [],
                    "title": "首批快讯",
                    "summary": "首批快讯正文",
                    "published_at": "2026-12-03 09:00:00",
                    "timestamp": 1796259600,
                    "importance": "normal",
                    "category": "a_stock",
                    "tags": [],
                    "stocks": [],
                    "url": "",
                }],
                True,
                None,
            )
        return ([], False, "财联社请求失败: Timeout")

    def fake_em(limit=50):
        return (
            [{
                "id": "eastmoney:1",
                "source": "eastmoney",
                "source_label": "东方财富",
                "also_sources": [],
                "title": "东财快讯",
                "summary": "东财正常返回",
                "published_at": "2026-12-03 09:05:00",
                "timestamp": 1796259900,
                "importance": "normal",
                "category": "macro",
                "tags": [],
                "stocks": [],
                "url": "",
            }],
            True,
            None,
        )

    def fake_wscn(limit=50):
        return ([], False, "华尔街见闻 HTTP 503")

    monkeypatch.setitem(news._FETCHERS, "cls", fake_cls)
    monkeypatch.setitem(news._FETCHERS, "eastmoney", fake_em)
    monkeypatch.setitem(news._FETCHERS, "wallstreetcn", fake_wscn)

    feed1 = news.get_news_feed()
    status1 = {s["source"]: s for s in feed1["sources"]}
    assert status1["cls"]["status"] == "ok"
    assert status1["eastmoney"]["status"] == "ok"
    assert status1["wallstreetcn"]["status"] == "error"
    assert len(feed1["items"]) == 2

    # 推进时间超过 TTL_NEWS，模拟 cls 二次失败
    clock["now"] = 1000.0 + news.TTL_NEWS + 10
    feed2 = news.get_news_feed()
    status2 = {s["source"]: s for s in feed2["sources"]}
    assert status2["cls"]["status"] == "stale"
    assert status2["cls"]["count"] == 1
    assert "Timeout" in (status2["cls"]["error"] or "")
    assert status2["eastmoney"]["status"] == "ok"
    # 旧 cls 快照保留，未被空结果覆盖
    assert {it["id"] for it in feed2["items"]} == {"cls:1", "eastmoney:1"}


def test_cross_source_dedup_merges_sources_and_stocks():
    raw = [
        {
            "id": "eastmoney:2",
            "source": "eastmoney",
            "source_label": "东方财富",
            "also_sources": [],
            "title": "央行今日开展1000亿元7天期逆回购操作，利率维持1.5%不变",
            "summary": "央行今日开展1000亿元7天期逆回购操作，中标利率为1.50%，与此前持平。",
            "published_at": "2026-12-03 09:20:00",
            "timestamp": 1796260800,
            "importance": "normal",
            "category": "macro",
            "tags": [],
            "stocks": [{"code": "600000", "name": "浦发银行"}],
            "url": "https://em/1",
        },
        {
            "id": "cls:2",
            "source": "cls",
            "source_label": "财联社",
            "also_sources": [],
            "title": "央行今日开展1000亿元7天期逆回购操作",
            "summary": "【财联社12月3日电】央行今日开展1000亿元7天期逆回购操作，利率维持1.5%不变，中标利率为1.50%。",
            "published_at": "2026-12-03 09:19:40",
            "timestamp": 1796260780,
            "importance": "high",
            "category": "macro",
            "tags": ["货币政策"],
            "stocks": [{"code": "601398", "name": "工商银行"}],
            "url": "https://cls/2",
        },
    ]

    deduped = news._dedup_items(raw)
    assert len(deduped) == 1
    merged = deduped[0]
    assert merged["source"] == "cls"
    assert merged["importance"] == "high"
    assert merged["also_sources"] == ["东方财富"]
    assert {s["code"] for s in merged["stocks"]} == {"601398", "600000"}


def test_news_feed_route_filters_and_pagination(monkeypatch):
    monkeypatch.setattr(
        news,
        "_FETCHERS",
        {
            "cls": lambda limit=50: (
                [
                    {
                        "id": "cls:10",
                        "source": "cls",
                        "source_label": "财联社",
                        "also_sources": [],
                        "title": "中际旭创发布光模块新品",
                        "summary": "800G/1.6T 硅光出货提速",
                        "published_at": "2026-12-03 09:30:00",
                        "timestamp": 1796261400,
                        "importance": "high",
                        "category": "a_stock",
                        "tags": ["光通信"],
                        "stocks": [{"code": "300308", "name": "中际旭创"}],
                        "url": "",
                    },
                    {
                        "id": "cls:9",
                        "source": "cls",
                        "source_label": "财联社",
                        "also_sources": [],
                        "title": "统计局公布PMI数据",
                        "summary": "制造业PMI回升至荣枯线上方",
                        "published_at": "2026-12-03 09:15:00",
                        "timestamp": 1796260500,
                        "importance": "normal",
                        "category": "macro",
                        "tags": ["宏观"],
                        "stocks": [],
                        "url": "",
                    },
                ],
                True,
                None,
            ),
            "eastmoney": lambda limit=50: (
                [
                    {
                        "id": "eastmoney:8",
                        "source": "eastmoney",
                        "source_label": "东方财富",
                        "also_sources": [],
                        "title": "美股期货盘前走高",
                        "summary": "纳斯达克100期货涨0.4%",
                        "published_at": "2026-12-03 09:00:00",
                        "timestamp": 1796259600,
                        "importance": "normal",
                        "category": "global",
                        "tags": [],
                        "stocks": [],
                        "url": "",
                    }
                ],
                True,
                None,
            ),
            "wallstreetcn": lambda limit=50: ([], False, "skip"),
        },
    )
    monkeypatch.setattr(astock, "tencent_quote", lambda codes: {})

    client = TestClient(main.app)

    # 非法参数返回 400
    assert client.get("/api/news/feed?source=invalid").status_code == 400
    assert client.get("/api/news/feed?category=invalid").status_code == 400

    # 分页：limit=2 时 has_more=True 且返回 next_before
    r1 = client.get("/api/news/feed?limit=2")
    assert r1.status_code == 200
    d1 = r1.json()
    assert [it["id"] for it in d1["items"]] == ["cls:10", "cls:9"]
    assert d1["has_more"] is True
    assert d1["next_before"] == 1796260500

    r2 = client.get(f"/api/news/feed?limit=2&before={d1['next_before']}")
    assert r2.status_code == 200
    d2 = r2.json()
    assert [it["id"] for it in d2["items"]] == ["eastmoney:8"]
    assert d2["has_more"] is False

    # 关键词按股票代码与股票名称过滤
    r_q = client.get("/api/news/feed?q=300308")
    assert [it["id"] for it in r_q.json()["items"]] == ["cls:10"]

    # 仅看要闻 + 分类筛选
    r_imp = client.get("/api/news/feed?important_only=true")
    assert [it["id"] for it in r_imp.json()["items"]] == ["cls:10"]

    r_macro = client.get("/api/news/feed?category=macro")
    assert [it["id"] for it in r_macro.json()["items"]] == ["cls:9"]
