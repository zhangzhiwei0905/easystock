"""持仓服务 — SQLite CRUD（鉴权已迁出到 services/auth.py）。

安全：持仓接口必须带有效 session token，service 层所有读写按 user_id 过滤。
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime
from zoneinfo import ZoneInfo

from services import astock
from services.db import get_conn as _conn

SHANGHAI = ZoneInfo("Asia/Shanghai")


def business_date(now: datetime | None = None) -> str:
    """Return the A-share business date in Asia/Shanghai."""
    moment = now or datetime.now(SHANGHAI)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=SHANGHAI)
    else:
        moment = moment.astimezone(SHANGHAI)
    return moment.date().isoformat()


def init_db() -> None:
    with _conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS holdings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL,
                name TEXT,
                cost REAL NOT NULL,
                shares REAL NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                pnl_start_date TEXT,
                pnl_start_shares REAL NOT NULL DEFAULT 0,
                pnl_start_cash REAL NOT NULL DEFAULT 0
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS portfolio_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                holding_id INTEGER,
                code TEXT NOT NULL,
                name TEXT,
                side TEXT NOT NULL CHECK(side IN ('buy', 'sell')),
                price REAL NOT NULL,
                shares REAL NOT NULL,
                trade_date TEXT NOT NULL,
                note TEXT DEFAULT '',
                cost_before REAL NOT NULL DEFAULT 0,
                shares_before REAL NOT NULL DEFAULT 0,
                cost_after REAL NOT NULL DEFAULT 0,
                shares_after REAL NOT NULL DEFAULT 0,
                realized_pnl REAL NOT NULL DEFAULT 0,
                fee REAL NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY(holding_id) REFERENCES holdings(id)
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_portfolio_trades_code_date "
            "ON portfolio_trades(code, trade_date DESC, id DESC)"
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(portfolio_trades)").fetchall()}
        if "fee" not in cols:
            conn.execute("ALTER TABLE portfolio_trades ADD COLUMN fee REAL NOT NULL DEFAULT 0")
        holding_cols = {r["name"] for r in conn.execute("PRAGMA table_info(holdings)").fetchall()}
        if "updated_at" not in holding_cols:
            conn.execute("ALTER TABLE holdings ADD COLUMN updated_at TEXT")
            conn.execute("UPDATE holdings SET updated_at = created_at WHERE updated_at IS NULL")
        if "pnl_start_date" not in holding_cols:
            conn.execute("ALTER TABLE holdings ADD COLUMN pnl_start_date TEXT")
        if "pnl_start_shares" not in holding_cols:
            conn.execute(
                "ALTER TABLE holdings ADD COLUMN pnl_start_shares REAL NOT NULL DEFAULT 0"
            )
        if "pnl_start_cash" not in holding_cols:
            conn.execute(
                "ALTER TABLE holdings ADD COLUMN pnl_start_cash REAL NOT NULL DEFAULT 0"
            )


# ── 交易费用（佣金 + 印花税 + 过户费）────────────────────────────────────
# 费率按用户实际券商账户设置，非法定部分（佣金/过户费）如有调整需改这里。
COMMISSION_RATE = 0.0002    # 佣金费率 万2（券商普通股票交易费率，大宗交易另计不适用此处）
COMMISSION_MIN = 5.0        # 单笔最低佣金 5 元（多数券商设有此下限）
STAMP_DUTY_RATE = 0.0005    # 印花税，仅卖出单向收取，法定固定费率
SH_TRANSFER_RATE = 0.00001  # 沪市过户费，买卖双向，万0.1（2023新费率）；深市不收


def _is_sh_listed(code: str) -> bool:
    return code.startswith(("60", "68"))  # 沪市主板/科创板，深市/北交所无过户费


def calc_fee(code: str, price: float, shares: float, side: str) -> float:
    """估算单笔交易的手续费（佣金+印花税+过户费），用于把「今日盈亏/已实现盈亏」
    从纯盯市价格差还原成券商 App 里看到的税后净额。规则见上方费率常量。"""
    amount = price * shares
    commission = max(amount * COMMISSION_RATE, COMMISSION_MIN)
    is_etf = astock.is_fund_code(code)
    stamp_duty = amount * STAMP_DUTY_RATE if (side == "sell" and not is_etf) else 0.0
    transfer_fee = amount * SH_TRANSFER_RATE if _is_sh_listed(code) else 0.0
    return round(commission + stamp_duty + transfer_fee, 2)


# ── 持仓 CRUD（按 user_id 隔离）────────────────────────────────────────
def _holding_availability_from_conn(
    conn: sqlite3.Connection,
    user_id: int,
    trade_date: str,
    codes: tuple[str, ...] | None = None,
) -> dict[str, dict]:
    """Calculate T+1 availability for one account on a trade date.

    A same-day manual ``today_buy`` snapshot and every same-day buy trade are
    locked. Sells never create availability; the remaining shares are compared
    with that day's buy quantity, so all shares left after a partial intraday
    exit are locked when they came from today's buys.
    """
    date.fromisoformat(trade_date)
    code_filter = ""
    params: list = [user_id]
    if codes is not None:
        if not codes:
            return {}
        placeholders = ",".join("?" for _ in codes)
        code_filter = f" AND code IN ({placeholders})"
        params.extend(codes)

    rows = conn.execute(
        "SELECT code, SUM(shares) AS shares, "
        "SUM(CASE WHEN pnl_start_date=? THEN pnl_start_shares ELSE 0 END) "
        "AS snapshot_buy_shares FROM holdings "
        "WHERE shares>0 AND user_id=?" + code_filter + " GROUP BY code",
        [trade_date, *params],
    ).fetchall()
    if not rows:
        return {}

    trade_params: list = [user_id, trade_date, *((codes or ()) if codes is not None else ())]
    trade_code_filter = ""
    if codes is not None:
        placeholders = ",".join("?" for _ in codes)
        trade_code_filter = f" AND code IN ({placeholders})"
    trade_rows = conn.execute(
        "SELECT code, SUM(shares) AS buy_shares FROM portfolio_trades "
        "WHERE user_id=? AND trade_date=? AND side='buy'" + trade_code_filter +
        " GROUP BY code",
        trade_params,
    ).fetchall()
    bought_today = {
        row["code"]: float(row["buy_shares"] or 0) for row in trade_rows
    }

    availability: dict[str, dict] = {}
    for row in rows:
        code = str(row["code"])
        shares = max(float(row["shares"] or 0), 0.0)
        today_buy = max(
            float(row["snapshot_buy_shares"] or 0) + bought_today.get(code, 0.0),
            0.0,
        )
        locked = min(shares, today_buy)
        sellable = max(shares - today_buy, 0.0)
        availability[code] = {
            "trade_date": trade_date,
            "shares": round(shares, 2),
            "today_buy_shares": round(today_buy, 2),
            "sellable_shares": round(sellable, 2),
            "locked_shares": round(locked, 2),
            "t1_locked": locked > 0,
        }
    return availability


def holding_availability(
    user_id: int,
    trade_date: str | None = None,
    codes: tuple[str, ...] | None = None,
) -> dict[str, dict]:
    """Public per-code availability query used by portfolio and alert views."""
    trade_day = trade_date or business_date()
    init_db()
    try:
        with _conn() as conn:
            return _holding_availability_from_conn(
                conn, user_id, trade_day, codes=codes)
    except sqlite3.OperationalError:
        # Older tests/DB snapshots may not have auth's user_id migration yet.
        # A preview or read-only caller should see no account position, not 500.
        return {}


def _combine_holding_rows(rows: list[sqlite3.Row]) -> dict:
    """Aggregate multiple holding rows for the same (user_id, code)."""
    total_shares = sum(float(r["shares"] or 0) for r in rows)
    total_cost_val = sum(
        float(r["cost"] or 0) * float(r["shares"] or 0) for r in rows
    )
    cost = (
        (total_cost_val / total_shares)
        if total_shares > 0
        else float(rows[-1]["cost"] or 0)
    )
    name = next((str(r["name"]) for r in reversed(rows) if r["name"]), "")
    latest_date = max(
        (r["pnl_start_date"] for r in rows if r["pnl_start_date"]),
        default=None,
    )
    if latest_date and total_shares > 0:
        snap_shares = sum(
            float(r["pnl_start_shares"] or 0)
            for r in rows
            if r["pnl_start_date"] == latest_date
        )
        snap_cash = sum(
            float(r["pnl_start_cash"] or 0)
            for r in rows
            if r["pnl_start_date"] == latest_date
        )
    else:
        latest_date = None
        snap_shares = 0.0
        snap_cash = 0.0
    return {
        "shares": total_shares,
        "cost": cost,
        "cost_value": total_cost_val,
        "name": name,
        "pnl_start_date": latest_date,
        "pnl_start_shares": snap_shares,
        "pnl_start_cash": snap_cash,
    }


def dedupe_holdings(user_id: int | None = None) -> int:
    """Merge any duplicate (user_id, code) rows in holdings and return deleted count."""
    with _conn() as conn:
        cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(holdings)").fetchall()
        }
        if "user_id" not in cols:
            return 0
        sql = (
            "SELECT user_id, code FROM holdings "
            "WHERE user_id IS NOT NULL "
        )
        params: list = []
        if user_id is not None:
            sql += "AND user_id=? "
            params.append(user_id)
        sql += "GROUP BY user_id, code HAVING COUNT(*) > 1"
        dup_groups = conn.execute(sql, params).fetchall()
        if not dup_groups:
            return 0

        deleted = 0
        with conn:
            for grp in dup_groups:
                uid = int(grp["user_id"])
                code = str(grp["code"])
                rows = conn.execute(
                    "SELECT id, code, name, cost, shares, "
                    "pnl_start_date, pnl_start_shares, pnl_start_cash "
                    "FROM holdings WHERE user_id=? AND code=? ORDER BY id",
                    (uid, code),
                ).fetchall()
                if len(rows) <= 1:
                    continue
                primary_id = int(rows[0]["id"])
                dup_ids = [int(r["id"]) for r in rows[1:]]
                combined = _combine_holding_rows(rows)
                conn.execute(
                    "UPDATE holdings SET name=?, cost=?, shares=?, "
                    "updated_at=datetime('now'), pnl_start_date=?, "
                    "pnl_start_shares=?, pnl_start_cash=? WHERE id=?",
                    (
                        combined["name"],
                        combined["cost"],
                        combined["shares"],
                        combined["pnl_start_date"],
                        combined["pnl_start_shares"],
                        combined["pnl_start_cash"],
                        primary_id,
                    ),
                )
                placeholders = ",".join("?" for _ in dup_ids)
                conn.execute(
                    f"UPDATE portfolio_trades SET holding_id=? "
                    f"WHERE holding_id IN ({placeholders})",
                    [primary_id, *dup_ids],
                )
                cur = conn.execute(
                    f"DELETE FROM holdings WHERE id IN ({placeholders})",
                    dup_ids,
                )
                deleted += int(cur.rowcount or 0)
        return deleted


def list_holdings(
    user_id: int, trade_date: str | None = None
) -> list[dict]:
    trade_day = trade_date or business_date()
    availability = holding_availability(user_id, trade_day)
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, code, name, cost, shares, created_at, updated_at, "
            "pnl_start_date, pnl_start_shares, pnl_start_cash FROM holdings "
            "WHERE user_id=? ORDER BY id",
            (user_id,),
        ).fetchall()
    result: list[dict] = []
    for row in rows:
        item = dict(row)
        row_shares = float(item.get("shares") or 0)
        item["shares"] = round(row_shares, 2)
        avail = availability.get(item["code"])
        if avail and row_shares > 0:
            item.update({
                "trade_date": avail["trade_date"],
                "today_buy_shares": avail["today_buy_shares"],
                "sellable_shares": avail["sellable_shares"],
                "locked_shares": avail["locked_shares"],
                "t1_locked": avail["t1_locked"],
            })
        else:
            item.update({
                "trade_date": trade_day,
                "today_buy_shares": 0.0,
                "sellable_shares": round(max(row_shares, 0.0), 2),
                "locked_shares": 0.0,
                "t1_locked": False,
            })
        result.append(item)
    return result


def add_holding(
    user_id: int,
    code: str,
    cost: float,
    shares: float,
    name: str = "",
    pnl_start_date: str | None = None,
    pnl_start_shares: float = 0,
    pnl_start_cash: float = 0,
) -> int:
    add_shares = float(shares or 0)
    add_cost = float(cost or 0)
    with _conn() as conn:
        with conn:
            existing_rows = conn.execute(
                "SELECT id, code, name, cost, shares, "
                "pnl_start_date, pnl_start_shares, pnl_start_cash "
                "FROM holdings WHERE user_id=? AND code=? ORDER BY id",
                (user_id, code),
            ).fetchall()
            if not existing_rows:
                cur = conn.execute(
                    "INSERT INTO holdings (user_id, code, name, cost, shares, updated_at, "
                    "pnl_start_date, pnl_start_shares, pnl_start_cash) "
                    "VALUES (?,?,?,?,?, datetime('now'), ?,?,?)",
                    (
                        user_id, code, name, add_cost, add_shares,
                        pnl_start_date, pnl_start_shares, pnl_start_cash,
                    ))
                return cur.lastrowid

            combined = _combine_holding_rows(existing_rows)
            old_shares = combined["shares"]
            old_cost_val = combined["cost_value"]
            new_shares = old_shares + add_shares
            new_cost = (
                ((old_cost_val + add_cost * add_shares) / new_shares)
                if new_shares > 0
                else add_cost
            )
            new_name = name or combined["name"]
            if pnl_start_date:
                if combined["pnl_start_date"] == pnl_start_date and old_shares > 0:
                    new_pnl_date = pnl_start_date
                    new_pnl_shares = combined["pnl_start_shares"] + float(pnl_start_shares or 0)
                    new_pnl_cash = combined["pnl_start_cash"] + float(pnl_start_cash or 0)
                else:
                    new_pnl_date = pnl_start_date
                    new_pnl_shares = float(pnl_start_shares or 0)
                    new_pnl_cash = float(pnl_start_cash or 0)
            elif old_shares > 0:
                new_pnl_date = combined["pnl_start_date"]
                new_pnl_shares = combined["pnl_start_shares"]
                new_pnl_cash = combined["pnl_start_cash"]
            else:
                new_pnl_date = None
                new_pnl_shares = 0.0
                new_pnl_cash = 0.0

            primary_id = int(existing_rows[0]["id"])
            conn.execute(
                "UPDATE holdings SET name=?, cost=?, shares=?, "
                "updated_at=datetime('now'), pnl_start_date=?, "
                "pnl_start_shares=?, pnl_start_cash=? WHERE id=?",
                (
                    new_name,
                    new_cost,
                    new_shares,
                    new_pnl_date,
                    new_pnl_shares,
                    new_pnl_cash,
                    primary_id,
                ),
            )
            if len(existing_rows) > 1:
                dup_ids = [int(r["id"]) for r in existing_rows[1:]]
                placeholders = ",".join("?" for _ in dup_ids)
                conn.execute(
                    f"UPDATE portfolio_trades SET holding_id=? "
                    f"WHERE holding_id IN ({placeholders})",
                    [primary_id, *dup_ids],
                )
                conn.execute(
                    f"DELETE FROM holdings WHERE id IN ({placeholders})",
                    dup_ids,
                )
            return primary_id


def update_holding(
    user_id: int,
    hid: int,
    cost: float,
    shares: float,
    business_date: str | None = None,
) -> None:
    with _conn() as conn:
        with conn:
            row = conn.execute(
                "SELECT code, shares, pnl_start_date, pnl_start_shares "
                "FROM holdings WHERE id=? AND user_id=?",
                (hid, user_id),
            ).fetchone()
            if not row:
                return
            has_today_trade = bool(
                business_date
                and conn.execute(
                    "SELECT 1 FROM portfolio_trades "
                    "WHERE user_id=? AND code=? AND trade_date=? LIMIT 1",
                    (user_id, row["code"], business_date),
                ).fetchone()
            )
            is_pure_same_day_snapshot = (
                business_date is not None
                and row["pnl_start_date"] == business_date
                and abs(float(row["pnl_start_shares"] or 0) - float(row["shares"] or 0)) < 1e-6
                and not has_today_trade
            )
            if is_pure_same_day_snapshot:
                conn.execute(
                    "UPDATE holdings SET cost=?, shares=?, updated_at=datetime('now'), "
                    "pnl_start_shares=?, pnl_start_cash=? WHERE id=? AND user_id=?",
                    (cost, shares, shares, cost * shares, hid, user_id),
                )
            else:
                conn.execute(
                    "UPDATE holdings SET cost=?, shares=?, updated_at=datetime('now') "
                    "WHERE id=? AND user_id=?",
                    (cost, shares, hid, user_id),
                )


def delete_holding(user_id: int, hid: int) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM holdings WHERE id=? AND user_id=?", (hid, user_id))


# ── 模拟交易流水（按 user_id 隔离）─────────────────────────────────────
def _holding_by_code(conn: sqlite3.Connection, user_id: int, code: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, code, name, cost, shares FROM holdings "
        "WHERE user_id=? AND code=? ORDER BY id LIMIT 1",
        (user_id, code),
    ).fetchone()


def record_trade(
    user_id: int,
    code: str,
    name: str,
    side: str,
    price: float,
    shares: float,
    trade_date: str,
    note: str = "",
) -> dict:
    if side not in {"buy", "sell"}:
        raise ValueError("交易方向必须是 buy 或 sell")
    if price <= 0:
        raise ValueError("交易价格必须大于 0")
    if shares <= 0:
        raise ValueError("交易数量必须大于 0")

    fee = calc_fee(code, price, shares, side)

    with _conn() as conn:
        with conn:
            holding = _holding_by_code(conn, user_id, code)
            old_cost = float(holding["cost"] or 0) if holding else 0.0
            old_shares = float(holding["shares"] or 0) if holding else 0.0
            realized_pnl = 0.0

            if side == "buy":
                new_shares = old_shares + shares
                # 买入手续费计入成本，摊薄到持仓均价里
                new_cost = ((old_cost * old_shares) + (price * shares + fee)) / new_shares
                if holding:
                    holding_id = holding["id"]
                    new_name = name or holding["name"] or ""
                    conn.execute(
                        "UPDATE holdings SET name=?, cost=?, shares=?, updated_at=datetime('now') "
                        "WHERE id=?",
                        (new_name, new_cost, new_shares, holding_id),
                    )
                else:
                    cur = conn.execute(
                        "INSERT INTO holdings (user_id, code, name, cost, shares, updated_at) "
                        "VALUES (?,?,?,?,?, datetime('now'))",
                        (user_id, code, name, new_cost, new_shares),
                    )
                    holding_id = cur.lastrowid
            else:
                availability = _holding_availability_from_conn(
                    conn, user_id, trade_date, codes=(code,)).get(code, {})
                sellable = float(availability.get("sellable_shares") or 0)
                locked = float(availability.get("locked_shares") or 0)
                if not holding or old_shares < shares:
                    raise ValueError("卖出数量不能超过当前持仓")
                if shares > sellable:
                    is_today = trade_date == business_date()
                    day_label = "今日" if is_today else f"{trade_date} 当日"
                    raise ValueError(
                        f"{day_label}可卖 {sellable:g} 股，另有 {locked:g} 股为"
                        f"{'今日' if is_today else '当日'}买入，"
                        "需 T+1 后才能卖出"
                    )
                new_shares = old_shares - shares
                new_cost = old_cost if new_shares > 0 else 0.0
                # 卖出手续费从已实现盈亏里扣除，还原到手净收益
                realized_pnl = (price - old_cost) * shares - fee
                holding_id = holding["id"]
                new_name = name or holding["name"] or ""
                conn.execute(
                    "UPDATE holdings SET name=?, cost=?, shares=?, updated_at=datetime('now') "
                    "WHERE id=?",
                    (new_name, new_cost, new_shares, holding_id),
                )

            cur = conn.execute(
                """INSERT INTO portfolio_trades (
                    user_id, holding_id, code, name, side, price, shares, trade_date, note,
                    cost_before, shares_before, cost_after, shares_after, realized_pnl, fee
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    user_id, holding_id, code, name, side, price, shares, trade_date, note,
                    old_cost, old_shares, new_cost, new_shares, realized_pnl, fee,
                ),
            )
            trade_id = cur.lastrowid
            updated = conn.execute(
                "SELECT id, code, name, cost, shares FROM holdings WHERE id=?",
                (holding_id,),
            ).fetchone()

    return {"trade_id": trade_id, "holding": dict(updated),
            "realized_pnl": realized_pnl, "fee": fee}


def list_trades(user_id: int, code: str | None = None, limit: int = 200) -> list[dict]:
    limit = max(1, min(limit, 1000))
    base = ("SELECT id, holding_id, code, name, side, price, shares, trade_date, "
            "note, cost_before, shares_before, cost_after, shares_after, "
            "realized_pnl, fee, created_at FROM portfolio_trades WHERE user_id=?")
    with _conn() as conn:
        if code:
            rows = conn.execute(
                base + " AND code=? ORDER BY trade_date DESC, id DESC LIMIT ?",
                (user_id, code, limit)).fetchall()
        else:
            rows = conn.execute(
                base + " ORDER BY trade_date DESC, id DESC LIMIT ?",
                (user_id, limit)).fetchall()
    return [dict(r) for r in rows]


def trades_by_date(user_id: int, trade_date: str) -> dict[str, dict]:
    """按 code 聚合指定交易日的买/卖数量与成交额。

    返回 {code: {buy_shares, buy_cash, sell_shares, sell_cash}}。
    用于计算「当日参考盈亏」——必须知道当日买卖了多少，
    才能还原昨日收盘时的持仓数量。
    buy_cash / sell_cash 已扣除手续费（佣金+印花税+过户费），
    是买入实际付出/卖出实际到账的净现金，使当日盈亏能对齐券商 App 的税后口径。
    """
    agg: dict[str, dict] = {}
    with _conn() as conn:
        rows = conn.execute(
            "SELECT code, side, "
            "SUM(shares) AS sh, SUM(price * shares) AS cash, SUM(fee) AS fee_sum "
            "FROM portfolio_trades WHERE user_id=? AND trade_date=? "
            "GROUP BY code, side",
            (user_id, trade_date),
        ).fetchall()
    for r in rows:
        item = agg.setdefault(r["code"], {
            "buy_shares": 0.0, "buy_cash": 0.0,
            "sell_shares": 0.0, "sell_cash": 0.0,
        })
        gross = float(r["cash"] or 0)
        fee_sum = float(r["fee_sum"] or 0)
        if r["side"] == "buy":
            item["buy_shares"] = float(r["sh"] or 0)
            item["buy_cash"] = gross + fee_sum
        else:
            item["sell_shares"] = float(r["sh"] or 0)
            item["sell_cash"] = gross - fee_sum
    return agg


def trade_stats_by_code(user_id: int) -> dict[str, dict]:
    stats: dict[str, dict] = {}
    for trade in list_trades(user_id, limit=1000):
        code = trade["code"]
        item = stats.setdefault(code, {
            "trade_count": 0,
            "realized_pnl": 0.0,
            "last_trade_date": "",
            "last_trade_side": "",
        })
        item["trade_count"] += 1
        item["realized_pnl"] += float(trade["realized_pnl"] or 0)
        if not item["last_trade_date"]:
            item["last_trade_date"] = trade["trade_date"]
            item["last_trade_side"] = trade["side"]
    return stats
