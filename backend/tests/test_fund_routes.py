"""routers/fund.py 单测 — monkeypatch service 层，验证展示组装与用户隔离。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _stub_upstream(monkeypatch):
    """默认把上游封装替换为内存 fixture，路由测试不触网。"""
    from services import fund as fund_service
    from routers import fund as fund_router

    monkeypatch.setattr(fund_service, "fund_valuations", _fake_valuations)
    monkeypatch.setattr(fund_service, "cached_stock_holdings", _fake_cached_holdings)
    monkeypatch.setattr(fund_service, "fund_stock_holdings", _fake_cached_holdings)
    monkeypatch.setattr(fund_service, "fund_asset_allocation", lambda code: ALLOCATION)
    monkeypatch.setattr(fund_service, "fund_nav_history",
                        lambda code, days=30: NAV_HISTORY)
    monkeypatch.setattr(fund_router.astock, "tencent_quote", _fake_quotes)
    monkeypatch.setattr(fund_router.astock, "tencent_us_stock", _fake_us_stock)
    monkeypatch.setattr(fund_router.astock, "tencent_us_index", _fake_us_index)
    yield


# ── fixture ──────────────────────────────────────────────────────────

VALUATIONS = {
    "161725": {"code": "161725", "name": "招商中证白酒指数(LOF)A",
               "gsz": 0.555, "gszzl": 0.25, "gztime": "2026-08-20 10:34",
               "nav": 0.5536, "pdate": "2026-08-19"},
    "110022": {"code": "110022", "name": "易方达消费行业股票",
               "gsz": None, "gszzl": None, "gztime": None,
               "nav": 2.925, "pdate": "2026-08-19"},
    # QDII：无盘中估值，重仓是美股（cached_stock_holdings 恒为空）
    "040046": {"code": "040046", "name": "华安纳斯达克100ETF联接(QDII)A",
               "gsz": None, "gszzl": None, "gztime": None,
               "nav": 2.09, "pdate": "2026-09-17"},
    # 名称命中纳指关键词但有官方估值：官方口径优先，不挂 ref_index
    "160213": {"code": "160213", "name": "国泰纳斯达克100指数",
               "gsz": 3.51, "gszzl": 0.5, "gztime": "2026-09-18 15:00",
               "nav": 3.49, "pdate": "2026-09-17"},
    # 南方纳指：无官方估值，重仓股缓存已热（美股），走加权估算
    "016452": {"code": "016452", "name": "南方纳斯达克100指数发起(QDII)A",
               "gsz": None, "gszzl": None, "gztime": None,
               "nav": 1.92, "pdate": "2026-09-17"},
}

HOLDINGS_016452 = {
    "report_date": "2026-06-30", "report_label": "2026年2季度",
    "stocks": [
        {"code": "AAPL", "name": "苹果", "ratio": 8.52,
         "shares_wan": 1844.0, "mv_wan": 619711.78},
        {"code": "NVDA", "name": "英伟达", "ratio": 7.41,
         "shares_wan": 2100.0, "mv_wan": 539487.0},
    ],
}

# 华安纳指实测：F10 最新季报停在 2022Q4（重仓占比 32%），估算须被过期守卫拦下
HOLDINGS_040046_STALE = {
    "report_date": "2022-12-08", "report_label": "2022年4季度",
    "stocks": [
        {"code": "AAPL", "name": "苹果", "ratio": 8.76,
         "shares_wan": 1900.0, "mv_wan": 300000.0},
    ],
}

US_STOCK_QUOTES = {
    "AAPL": {"name": "苹果", "price": 336.13, "change_pct": -0.26},
    "NVDA": {"name": "英伟达", "price": 222.27, "change_pct": 1.34},
}

US_INDEX = {
    "usndx": {"name": "纳斯达克100", "price": 29644.17,
              "quote_time": "2026-09-18 17:15:59",
              "change_amt": 197.19, "change_pct": 0.67},
}

HOLDINGS_110022 = {
    "report_date": "2026-06-30", "report_label": "2026年2季度",
    "stocks": [
        {"code": "600519", "name": "贵州茅台", "ratio": 9.77,
         "shares_wan": 80.0, "mv_wan": 94838.96},
        {"code": "000333", "name": "美的集团", "ratio": 9.31,
         "shares_wan": 1196.52, "mv_wan": 90372.87},
    ],
}

ALLOCATION = {"report_date": "2026-06-30", "stock": 87.19, "bond": 1.91, "cash": 10.81}

NAV_HISTORY = [
    {"date": "2026-08-19", "nav": 2.925, "acc_nav": 2.925, "change_pct": -0.07},
    {"date": "2026-08-18", "nav": 2.927, "acc_nav": 2.927, "change_pct": 0.83},
]


def _fake_valuations(codes):
    return {c: dict(VALUATIONS[c]) for c in codes if c in VALUATIONS}


def _fake_quotes(codes):
    table = {
        "600519": {"name": "贵州茅台", "price": 1500.0, "change_pct": 2.0},
        "000333": {"name": "美的集团", "price": 80.0, "change_pct": -1.0},
    }
    return {c: table[c] for c in codes if c in table}


def _fake_cached_holdings(code):
    table = {"110022": HOLDINGS_110022, "016452": HOLDINGS_016452,
             "040046": HOLDINGS_040046_STALE}
    return dict(table[code]) if code in table else {}


def _fake_us_stock(symbols):
    return {s: dict(US_STOCK_QUOTES[s]) for s in symbols if s in US_STOCK_QUOTES}


def _fake_us_index(symbols):
    return {s.lower(): dict(US_INDEX[s.lower()])
            for s in symbols if s.lower() in US_INDEX}


def _client():
    import main
    return TestClient(main.app)


def _token(c, name):
    return c.post("/api/auth/register",
                  json={"username": name, "password": "secret1"}).json()["token"]


def _add(c, token, code, amount=0, name=""):
    return c.post("/api/fund/list", headers={"Authorization": f"Bearer {token}"},
                  json={"code": code, "name": name, "amount": amount})


# ── 鉴权与入参 ────────────────────────────────────────────────────────

def test_fund_endpoints_require_auth():
    with _client() as c:
        assert c.get("/api/fund/list").status_code == 401
        assert c.get("/api/fund/search", params={"key": "白酒"}).status_code == 401
        assert c.get("/api/fund/detail/110022").status_code == 401


def test_add_fund_rejects_bad_code_and_duplicate():
    with _client() as c:
        t = _token(c, "fundbad")
        h = {"Authorization": f"Bearer {t}"}
        assert _add(c, t, "abc").status_code == 400
        assert _add(c, t, "161725").status_code == 200
        assert _add(c, t, "161725").status_code == 400  # 重复添加
        assert len(c.get("/api/fund/list", headers=h).json()["rows"]) == 1


# ── /list：今日收益与汇总 ─────────────────────────────────────────────

def test_list_today_pnl_is_amount_times_gszzl():
    with _client() as c:
        t = _token(c, "fundpnl")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "161725", amount=10000)
        data = c.get("/api/fund/list", headers=h).json()
        row = data["rows"][0]
        assert row["name"] == "招商中证白酒指数(LOF)A"
        assert row["change_pct"] == 0.25
        assert row["estimated"] is False
        assert row["today_pnl"] == 25.0  # 10000 × 0.25%
        assert data["summary"]["today_pnl"] == 25.0
        assert data["summary"]["estimated_pnl"] == 0.0
        assert data["summary"]["valued_count"] == 1
        assert data["summary"]["estimate_time"] == "2026-08-20 10:34"


def test_list_no_amount_shows_pct_only():
    with _client() as c:
        t = _token(c, "fundnoamt")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "161725", amount=0)
        data = c.get("/api/fund/list", headers=h).json()
        assert data["rows"][0]["change_pct"] == 0.25
        assert data["rows"][0]["today_pnl"] is None
        assert data["summary"]["today_pnl"] == 0.0


def test_list_estimated_for_no_valuation_fund():
    """无估值基金：缓存命中 → 重仓股加权估算（estimated）。

    加权 = 9.77%×2.0% /100 + 9.31%×(-1.0%) /100 = 0.1023 → 0.1
    """
    with _client() as c:
        t = _token(c, "fundest")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "110022", amount=10000)
        data = c.get("/api/fund/list", headers=h).json()
        row = data["rows"][0]
        assert row["gszzl"] is None
        assert row["change_pct"] == 0.1
        assert row["estimated"] is True
        assert row["need_warmup"] is False
        assert row["today_pnl"] == 10.0  # 10000 × 0.1%
        # 估算金额单独汇总，不混入官方口径
        assert data["summary"]["today_pnl"] == 0.0
        assert data["summary"]["estimated_pnl"] == 10.0
        assert data["summary"]["valued_count"] == 0


# ── /list：QDII 隔夜指数参考 ─────────────────────────────────────────

def test_list_qdii_attaches_overnight_index():
    """QDII 季报过期：估算被守卫拦下，挂隔夜纳指参考，不产生 change_pct。"""
    with _client() as c:
        t = _token(c, "fundqdii")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "040046", amount=764.29)
        data = c.get("/api/fund/list", headers=h).json()
        row = data["rows"][0]
        assert row["change_pct"] is None
        assert row["estimated"] is False      # 旧权重估算不生效
        assert row["today_pnl"] is None
        assert row["ref_index"] == {
            "symbol": "usNDX", "name": "纳斯达克100",
            "change_pct": 0.67, "quote_time": "2026-09-18 17:15:59",
        }
        # 参考口径不进任何汇总
        assert data["summary"]["today_pnl"] == 0.0
        assert data["summary"]["estimated_pnl"] == 0.0
        assert data["summary"]["valued_count"] == 0


def test_list_official_valuation_beats_overnight_index():
    """名称命中纳指关键词但有官方估值：ref_index 不挂，官方口径优先。"""
    with _client() as c:
        t = _token(c, "fundoffval")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "160213", amount=10000)
        data = c.get("/api/fund/list", headers=h).json()
        row = data["rows"][0]
        assert row["change_pct"] == 0.5
        assert row["today_pnl"] == 50.0
        assert row["ref_index"] is None


def test_list_qdii_index_unavailable_keeps_ref_none(monkeypatch):
    """指数源失败：ref_index 留空，前端回退「暂无盘中估值」。"""
    with _client() as c:
        from routers import fund as fund_router
        monkeypatch.setattr(fund_router.astock, "tencent_us_index",
                            lambda symbols: {})
        t = _token(c, "fundqdii2")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "040046")
        data = c.get("/api/fund/list", headers=h).json()
        assert data["rows"][0]["ref_index"] is None


def test_list_qdii_warm_cache_uses_us_stock_estimate():
    """QDII 重仓缓存已热：美股重仓加权估算（estimated），隔夜参考退位。

    加权 = 8.52%×(-0.26%) /100 + 7.41%×1.34% /100 = 0.08
    """
    with _client() as c:
        t = _token(c, "fundqdii3")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "016452", amount=10000)
        data = c.get("/api/fund/list", headers=h).json()
        row = data["rows"][0]
        assert row["change_pct"] == 0.08
        assert row["estimated"] is True
        assert row["need_warmup"] is False
        assert row["ref_index"] is None
        assert row["today_pnl"] == 8.0
        # 估算金额进估算口径汇总（与 A 股主动基金同口径）
        assert data["summary"]["today_pnl"] == 0.0
        assert data["summary"]["estimated_pnl"] == 8.0


def test_detail_qdii_holdings_carry_us_quotes():
    """详情页：美股重仓带实时行情与加权贡献。"""
    with _client() as c:
        t = _token(c, "fundqdii4")
        h = {"Authorization": f"Bearer {t}"}
        resp = c.get("/api/fund/detail/016452", headers=h)
        assert resp.status_code == 200
        hold = resp.json()["holdings"]
        assert hold["total_ratio"] == 15.93
        assert hold["weighted_change_pct"] == 0.08
        aapl = hold["stocks"][0]
        assert aapl["price"] == 336.13
        assert aapl["change_pct"] == -0.26
        assert aapl["contribution"] == -0.0222


def test_list_need_warmup_when_holdings_not_cached(monkeypatch):
    from services import fund as fund_service
    monkeypatch.setattr(fund_service, "cached_stock_holdings", lambda code: {})
    with _client() as c:
        t = _token(c, "fundwarm")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "110022", amount=10000)
        data = c.get("/api/fund/list", headers=h).json()
        row = data["rows"][0]
        assert row["change_pct"] is None
        assert row["need_warmup"] is True
        assert row["today_pnl"] is None
        assert data["summary"]["estimated_pnl"] == 0.0


def test_list_summary_sums_official_and_estimated_separately():
    with _client() as c:
        t = _token(c, "fundmix")
        h = {"Authorization": f"Bearer {t}"}
        _add(c, t, "161725", amount=10000)   # +25.0
        _add(c, t, "110022", amount=10000)   # 估算 +10.0
        data = c.get("/api/fund/list", headers=h).json()
        assert data["summary"]["today_pnl"] == 25.0
        assert data["summary"]["estimated_pnl"] == 10.0
        assert data["summary"]["count"] == 2
        assert data["summary"]["valued_count"] == 1


# ── CRUD 与用户隔离 ───────────────────────────────────────────────────

def test_update_amount_then_delete():
    with _client() as c:
        t = _token(c, "fundedit")
        h = {"Authorization": f"Bearer {t}"}
        created = _add(c, t, "161725", amount=10000).json()
        fid = created["id"]
        c.put(f"/api/fund/list/{fid}", headers=h, json={"amount": 20000})
        row = c.get("/api/fund/list", headers=h).json()["rows"][0]
        assert row["amount"] == 20000
        assert row["today_pnl"] == 50.0  # 20000 × 0.25%
        c.delete(f"/api/fund/list/{fid}", headers=h)
        assert c.get("/api/fund/list", headers=h).json()["rows"] == []


def test_users_isolated():
    with _client() as c:
        t1 = _token(c, "fundu1")
        t2 = _token(c, "fundu2")
        h1 = {"Authorization": f"Bearer {t1}"}
        h2 = {"Authorization": f"Bearer {t2}"}
        fid = _add(c, t1, "161725", amount=5000).json()["id"]

        # B 看不到 A 的自选，也改/删不动
        assert c.get("/api/fund/list", headers=h2).json()["rows"] == []
        c.put(f"/api/fund/list/{fid}", headers=h2, json={"amount": 999999})
        c.delete(f"/api/fund/list/{fid}", headers=h2)
        rows = c.get("/api/fund/list", headers=h1).json()["rows"]
        assert len(rows) == 1
        assert rows[0]["amount"] == 5000
        assert rows[0]["today_pnl"] == 12.5


# ── /detail ──────────────────────────────────────────────────────────

def test_detail_composes_holdings_quotes_allocation_nav():
    with _client() as c:
        t = _token(c, "funddetail")
        h = {"Authorization": f"Bearer {t}"}
        data = c.get("/api/fund/detail/110022", headers=h).json()
        assert data["code"] == "110022"
        assert data["name"] == "易方达消费行业股票"
        assert data["valuation"]["gszzl"] is None
        hold = data["holdings"]
        assert hold["report_date"] == "2026-06-30"
        assert hold["total_ratio"] == 19.08
        stocks = hold["stocks"]
        assert stocks[0]["change_pct"] == 2.0
        assert stocks[0]["contribution"] == 0.1954  # 9.77% × 2.0%
        assert stocks[1]["change_pct"] == -1.0
        assert stocks[1]["contribution"] == -0.0931
        assert hold["weighted_change_pct"] == 0.1
        assert data["asset_allocation"]["stock"] == 87.19
        assert data["asset_allocation"]["bond"] == 1.91
        assert data["asset_allocation"]["cash"] == 10.81
        assert data["nav_history"][0]["date"] == "2026-08-19"


def test_detail_missing_holdings_degrades_to_null(monkeypatch):
    from services import fund as fund_service
    from routers import fund as fund_router
    # 510300 无任何 fixture：全部空结构，不 500
    monkeypatch.setattr(fund_service, "fund_stock_holdings", lambda code: {})
    monkeypatch.setattr(fund_service, "fund_asset_allocation", lambda code: {})
    monkeypatch.setattr(fund_service, "fund_nav_history", lambda code, days=30: [])
    monkeypatch.setattr(fund_router.astock, "tencent_quote", lambda codes: {})
    with _client() as c:
        t = _token(c, "fundempty")
        data = c.get("/api/fund/detail/510300",
                     headers={"Authorization": f"Bearer {t}"}).json()
        assert data["holdings"] is None
        assert data["asset_allocation"] is None
        assert data["nav_history"] == []


def test_search_uses_service(monkeypatch):
    from services import fund as fund_service
    seen = {}
    monkeypatch.setattr(
        fund_service, "search_funds",
        lambda key, limit=8: (seen.update(key=key)) or [
            {"code": "161725", "name": "招商中证白酒指数(LOF)A"}])
    with _client() as c:
        t = _token(c, "fundsearch")
        resp = c.get("/api/fund/search", params={"key": "白酒"},
                     headers={"Authorization": f"Bearer {t}"})
        assert resp.status_code == 200
        assert resp.json()["results"][0]["code"] == "161725"
        assert seen["key"] == "白酒"
