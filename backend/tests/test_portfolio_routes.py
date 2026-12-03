from datetime import datetime

from fastapi.testclient import TestClient


def _client():
    import main
    return TestClient(main.app)


def _token(c, name):
    return c.post("/api/auth/register",
                  json={"username": name, "password": "secret1"}).json()["token"]


def test_holdings_require_auth():
    with _client() as c:
        assert c.get("/api/portfolio/holdings").status_code == 401


def test_holdings_isolated():
    with _client() as c:
        t1 = _token(c, "uu1")
        t2 = _token(c, "uu2")
        h1 = {"Authorization": f"Bearer {t1}"}
        h2 = {"Authorization": f"Bearer {t2}"}
        # u1 直接插入一条持仓（绕过实时报价依赖）：用 trades 接口买入
        c.post("/api/portfolio/trades", headers=h1,
               json={"code": "600000", "side": "buy", "price": 10.0, "shares": 100})
        assert len(c.get("/api/portfolio/holdings", headers=h1).json()["holdings"]) == 1
        assert c.get("/api/portfolio/holdings", headers=h2).json()["holdings"] == []


def test_today_pnl_counts_shares_sold_today(monkeypatch):
    """清仓当日的今日收益不应为 0：应按 (卖出价-昨收)×卖出股数 计入，并扣除卖出手续费
    （佣金+印花税），使其对齐券商 App 里的税后净额。"""
    from routers import portfolio as pf_router

    today = datetime.now().strftime("%Y-%m-%d")
    # 昨收 47.0；现价 48.0（已无持仓，现价仅作占位）
    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"002842": {"name": "翔鹭钨业", "price": 48.0,
                                  "last_close": 47.0, "change_pct": 2.13}})
    with _client() as c:
        t = _token(c, "selltest")
        h = {"Authorization": f"Bearer {t}"}
        # 昨日已持有 100 股（成本 51.46），今日 48.73 全部卖出
        c.post("/api/portfolio/trades", headers=h,
               json={"code": "002842", "side": "buy", "price": 51.46,
                     "shares": 100, "trade_date": "2026-06-29"})
        c.post("/api/portfolio/trades", headers=h,
               json={"code": "002842", "side": "sell", "price": 48.73,
                     "shares": 100, "trade_date": today})
        data = c.get("/api/portfolio/quotes", headers=h).json()
        row = data["rows"][0]
        # (48.73 - 47.0) × 100 - 卖出手续费(佣金5 + 印花税2.4365≈7.44) = 165.56
        assert row["today_pnl"] == 165.56
        assert data["summary"]["today_pnl"] == 165.56


def test_today_pnl_existing_holding_added_today_uses_last_close(monkeypatch):
    """今天录入系统的既有仓位不等于今天成交，默认按昨收计算今日盈亏。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"002458": {"name": "益生股份", "price": 10.23,
                                  "last_close": 10.52, "change_pct": -2.76}})
    with _client() as c:
        t = _token(c, "newholdtest")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "002458", "cost": 10.995, "shares": 1000})
        data = c.get("/api/portfolio/quotes", headers=h).json()
        row = data["rows"][0]
        assert row["today_pnl"] == -290.0
        assert row["pnl"] == -765.0
        assert data["summary"]["today_pnl"] == -290.0


def test_today_pnl_manual_today_buy_uses_cost_baseline(monkeypatch):
    """明确选择“今日买入”时，手工新增持仓从录入成本开始计算今日盈亏。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"002458": {"name": "益生股份", "price": 8.55,
                                  "last_close": 7.77, "change_pct": 10.04}})
    with _client() as c:
        t = _token(c, "todaybuytest")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "002458", "cost": 8.54, "shares": 300,
                     "source": "today_buy"})
        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert data["rows"][0]["today_pnl"] == 3.0
        assert data["rows"][0]["sellable_shares"] == 0.0
        assert data["rows"][0]["locked_shares"] == 300.0
        assert data["rows"][0]["t1_locked"] is True
        assert data["summary"]["today_pnl"] == 3.0


def test_add_holding_rejects_unknown_source():
    with _client() as c:
        t = _token(c, "badsource")
        response = c.post(
            "/api/portfolio/holdings",
            headers={"Authorization": f"Bearer {t}"},
            json={"code": "002458", "cost": 8.54, "shares": 300,
                  "source": "created_today"},
        )
        assert response.status_code == 422


def test_edit_manual_today_buy_updates_same_day_snapshot(monkeypatch):
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"002458": {"name": "益生股份", "price": 11.0,
                                  "last_close": 9.0, "change_pct": 22.22}})
    with _client() as c:
        t = _token(c, "todaybuyedit")
        h = {"Authorization": f"Bearer {t}"}
        created = c.post(
            "/api/portfolio/holdings", headers=h,
            json={"code": "002458", "cost": 10.0, "shares": 100,
                  "source": "today_buy"},
        ).json()
        c.put(
            f"/api/portfolio/holdings/{created['id']}", headers=h,
            json={"cost": 10.5, "shares": 200},
        )
        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert data["rows"][0]["today_pnl"] == 100.0


def test_today_pnl_edit_time_does_not_change_existing_baseline(monkeypatch):
    """编辑成本/数量是数据修正，不应被当作今天发生的一笔交易。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"000938": {"name": "紫光股份", "price": 36.0,
                                  "last_close": 30.0, "change_pct": 20.0}})
    with _client() as c:
        t = _token(c, "edittest")
        h = {"Authorization": f"Bearer {t}"}
        # 很早以前就建了一条 0 股的占位持仓（非今天新建）
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000938", "cost": 0, "shares": 0})
        import services.db as db_mod
        with db_mod.get_conn() as conn:
            conn.execute(
                "UPDATE holdings SET created_at='2020-01-01 00:00:00' WHERE code='000938'")
        holding_id = c.get("/api/portfolio/holdings", headers=h).json()["holdings"][0]["id"]
        c.put(f"/api/portfolio/holdings/{holding_id}", headers=h,
              json={"cost": 35.5, "shares": 100})
        data = c.get("/api/portfolio/quotes", headers=h).json()
        row = data["rows"][0]
        assert row["today_pnl"] == 600.0
        assert data["summary"]["today_pnl"] == 600.0


def test_manual_today_buy_cannot_be_sold_same_day(monkeypatch):
    """明确标记今日买入的持仓必须遵守 A 股 T+1，不能在当天模拟卖出。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"002458": {"name": "益生股份", "price": 11.0,
                                  "last_close": 9.0, "change_pct": 22.22}})
    with _client() as c:
        t = _token(c, "mixedflowtest")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "002458", "cost": 10.0, "shares": 100,
                     "source": "today_buy"})
        response = c.post(
            "/api/portfolio/trades", headers=h,
            json={"code": "002458", "side": "sell", "price": 11.0,
                  "shares": 100},
        )
        assert response.status_code == 400
        assert "T+1" in response.json()["detail"]
        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert data["rows"][0]["shares"] == 100.0
        assert data["rows"][0]["sellable_shares"] == 0.0


def test_add_holding_merges_existing_holding_with_today_buy(monkeypatch):
    """已有持仓再从底部以“今日买入”加仓时，应合并为同一持仓行并正确计算 T+1 与今日盈亏。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"000530": {"name": "冰山冷热", "price": 14.48,
                                  "last_close": 13.64, "change_pct": 6.16}})
    with _client() as c:
        t = _token(c, "merge_existing_today")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 16.55, "shares": 200,
                     "source": "existing"})
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 14.78, "shares": 200,
                     "source": "today_buy"})

        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert len(data["rows"]) == 1
        row = data["rows"][0]
        assert row["shares"] == 400.0
        assert row["cost"] == 15.665
        assert row["sellable_shares"] == 200.0
        assert row["locked_shares"] == 200.0
        assert row["t1_locked"] is True
        assert row["today_pnl"] == 108.0
        assert row["pnl"] == -474.0
        assert data["summary"]["market_value"] == 5792.0
        assert data["summary"]["today_pnl"] == 108.0


def test_add_holding_merges_reverse_order_today_buy_then_existing(monkeypatch):
    """先录今日买入再补录已有持仓，合并结果与今日盈亏应完全一致。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"000530": {"name": "冰山冷热", "price": 14.48,
                                  "last_close": 13.64, "change_pct": 6.16}})
    with _client() as c:
        t = _token(c, "merge_reverse")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 14.78, "shares": 200,
                     "source": "today_buy"})
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 16.55, "shares": 200,
                     "source": "existing"})

        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert len(data["rows"]) == 1
        row = data["rows"][0]
        assert row["shares"] == 400.0
        assert row["cost"] == 15.665
        assert row["sellable_shares"] == 200.0
        assert row["locked_shares"] == 200.0
        assert row["today_pnl"] == 108.0


def test_add_holding_merges_multiple_same_day_today_buys(monkeypatch):
    """同一日多次通过今日买入录入同一只股票时，应累加今日买入数量与成本现金流。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"000530": {"name": "冰山冷热", "price": 15.0,
                                  "last_close": 13.64, "change_pct": 9.97}})
    with _client() as c:
        t = _token(c, "merge_multi_today")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 14.0, "shares": 100,
                     "source": "today_buy"})
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 14.6, "shares": 200,
                     "source": "today_buy"})

        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert len(data["rows"]) == 1
        row = data["rows"][0]
        assert row["shares"] == 300.0
        assert row["sellable_shares"] == 0.0
        assert row["locked_shares"] == 300.0
        # 15*300 - (14*100 + 14.6*200) = 4500 - 4320 = 180
        assert row["today_pnl"] == 180.0


def test_edit_mixed_holding_does_not_overwrite_today_buy_snapshot(monkeypatch):
    """既有持仓合并今日买入后，编辑持仓成本不应把全部股数误算作今日买入快照。"""
    from routers import portfolio as pf_router

    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"000530": {"name": "冰山冷热", "price": 14.48,
                                  "last_close": 13.64, "change_pct": 6.16}})
    with _client() as c:
        t = _token(c, "edit_mixed")
        h = {"Authorization": f"Bearer {t}"}
        created = c.post("/api/portfolio/holdings", headers=h,
                         json={"code": "000530", "cost": 16.55, "shares": 200,
                               "source": "existing"}).json()
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 14.78, "shares": 200,
                     "source": "today_buy"})
        c.put(f"/api/portfolio/holdings/{created['id']}", headers=h,
              json={"cost": 15.6775, "shares": 400})

        data = c.get("/api/portfolio/quotes", headers=h).json()
        row = data["rows"][0]
        assert row["sellable_shares"] == 200.0
        assert row["locked_shares"] == 200.0
        assert row["today_pnl"] == 108.0


def test_add_holding_reuses_zero_share_row_after_same_day_sell(monkeypatch):
    """当日清仓后再通过今日买入重新建仓，应复用零股行并保留当日卖出盈亏。"""
    from routers import portfolio as pf_router
    from services import portfolio as pf_service

    today = pf_service.business_date()
    monkeypatch.setattr(
        pf_router.astock, "tencent_quote",
        lambda codes: {"000530": {"name": "冰山冷热", "price": 14.48,
                                  "last_close": 13.64, "change_pct": 6.16}})
    with _client() as c:
        t = _token(c, "reuse_zero")
        h = {"Authorization": f"Bearer {t}"}
        c.post("/api/portfolio/trades", headers=h,
               json={"code": "000530", "side": "buy", "price": 16.55,
                     "shares": 200, "trade_date": "2026-06-29"})
        c.post("/api/portfolio/trades", headers=h,
               json={"code": "000530", "side": "sell", "price": 14.50,
                     "shares": 200, "trade_date": today})
        c.post("/api/portfolio/holdings", headers=h,
               json={"code": "000530", "cost": 14.78, "shares": 100,
                     "source": "today_buy"})

        data = c.get("/api/portfolio/quotes", headers=h).json()
        assert len(data["rows"]) == 1
        row = data["rows"][0]
        assert row["shares"] == 100.0
        assert row["sellable_shares"] == 0.0
        assert row["locked_shares"] == 100.0
        # 卖出 200@14.50 (昨收 13.64, 手续费 6.45) = +165.55; 再买 100@14.78 (现价 14.48) = -30.0
        assert row["today_pnl"] == 135.55
