"""独立模拟操盘账户。

模拟账户消费观察池和持仓自动线里的价格信号：第一买点、买入区间下沿和
最后一道线。真实持仓的数量和成本不参与模拟；模拟账户有自己的现金、持仓、
T+1 和风控线。成交与跳过原因都落库，便于完整回看。

成交假设按用户确认的口径：价格触到目标线就成交，不考虑盘口深度与能否买到。
买入按目标线价成交，卖出/减仓按触发时现价成交；仍需遵守 100 股一手和 T+1。

为了更接近真人操作，V2 增加了这些硬约束：
- 买价必须离最后一道线至少 2%，没有止损线不买；
- 同一天跌破最后一道线或卖出/减仓后，当天不再买回；
- 只加盈利仓；亏损最多补一次，且要明显低于成本、离止损足够远；
- 同一只股票每天最多买一次（建仓、加仓合计）；
- 已持仓的最后一道线只上移不下移；
- 跌破减仓线本波只减一次，下一交易日站回减仓线后才允许下一次；
- 浮盈 10% 后把最后一道线提到成本价，浮盈 20% 卖一半；
- 止损后至少冷静一个交易日；
- 始终保留总资产 10% 的现金。
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from services.db import get_conn
from services.portfolio import calc_fee

logger = logging.getLogger(__name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")

INITIAL_CASH = 100_000.0
OPEN_RATIO = 0.20
ADD_RATIO = 0.10
MAX_POSITION_RATIO = 0.30
MAX_POSITIONS = 5
REDUCE_RATIO = 0.50
LOT_SIZE = 100
RISK_TOLERANCE = 0.0025
MIN_STOP_CUSHION = 0.02
RESCUE_ADD_DRAWDOWN = 0.03
MIN_CASH_RATIO = 0.10
BREAKEVEN_TRIGGER = 0.10
TAKE_PROFIT_TRIGGER = 0.20
TAKE_PROFIT_RATIO = 0.50

ACTION_LABELS = {
    "open": "建仓",
    "add": "加仓",
    "reduce": "减仓",
    "sell": "卖出",
}

DECISION_LABELS = {
    "skip_avoid": "今天别碰",
    "skip_cash": "现金不足",
    "skip_cash_reserve": "保留现金",
    "skip_max_positions": "持仓已满",
    "skip_max_weight": "仓位到顶",
    "skip_t1": "T+1 锁定",
    "skip_no_position": "没有可卖持仓",
    "skip_lot": "不足一手",
    "skip_no_stop": "没有止损线",
    "skip_below_stop": "已跌破最后一道线",
    "skip_stop_too_close": "离止损太近",
    "skip_add_losing": "亏损不加仓",
    "skip_add_limit": "今日已买入",
    "skip_cooldown": "冷静期",
}


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS paper_accounts (
              user_id INTEGER PRIMARY KEY,
              initial_cash REAL NOT NULL,
              cash REAL NOT NULL,
              started_on TEXT NOT NULL,
              last_seen_trade_id INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS paper_positions (
              user_id INTEGER NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              shares INTEGER NOT NULL,
              avg_cost REAL NOT NULL,
              last_price REAL,
              last_price_date TEXT,
              stop_price REAL,
              reduce_price REAL,
              buy_low REAL,
              buy_high REAL,
              levels_updated_on TEXT,
              reduce_done INTEGER NOT NULL DEFAULT 0,
              breakeven_active INTEGER NOT NULL DEFAULT 0,
              take_profit_done INTEGER NOT NULL DEFAULT 0,
              rescue_add_done INTEGER NOT NULL DEFAULT 0,
              opened_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY(user_id, code)
            );

            CREATE TABLE IF NOT EXISTS paper_trades (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              ts TEXT NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              action TEXT NOT NULL CHECK(action IN ('open','add','reduce','sell')),
              reason_code TEXT NOT NULL,
              reason TEXT NOT NULL,
              signal_key TEXT NOT NULL,
              event_id INTEGER,
              rule_id INTEGER,
              line TEXT,
              direction TEXT,
              trigger_price REAL NOT NULL,
              fill_price REAL NOT NULL,
              shares INTEGER NOT NULL,
              amount REAL NOT NULL,
              fee REAL NOT NULL,
              cash_after REAL NOT NULL,
              position_after INTEGER NOT NULL,
              avg_cost_after REAL NOT NULL,
              realized_pnl REAL NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              UNIQUE(user_id, signal_key)
            );
            CREATE INDEX IF NOT EXISTS idx_paper_trades_user_date
              ON paper_trades(user_id, trade_date DESC, id DESC);

            CREATE TABLE IF NOT EXISTS paper_decisions (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              ts TEXT NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              event_id INTEGER,
              line TEXT,
              direction TEXT,
              action TEXT NOT NULL,
              reason_code TEXT NOT NULL,
              reason TEXT NOT NULL,
              price REAL,
              signal_key TEXT NOT NULL,
              created_at TEXT NOT NULL,
              UNIQUE(user_id, signal_key)
            );
            CREATE INDEX IF NOT EXISTS idx_paper_decisions_user_date
              ON paper_decisions(user_id, trade_date DESC, id DESC);

            CREATE TABLE IF NOT EXISTS paper_equity_snapshots (
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              ts TEXT NOT NULL,
              cash REAL NOT NULL,
              market_value REAL NOT NULL,
              equity REAL NOT NULL,
              position_count INTEGER NOT NULL,
              PRIMARY KEY(user_id, trade_date)
            );

            CREATE TABLE IF NOT EXISTS paper_cooldowns (
              user_id INTEGER NOT NULL,
              code TEXT NOT NULL,
              resume_on TEXT NOT NULL,
              reason TEXT NOT NULL,
              created_at TEXT NOT NULL,
              PRIMARY KEY(user_id, code)
            );
            """
        )
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(paper_positions)").fetchall()
        }
        for column, ddl in (
            ("reduce_done",
             "ALTER TABLE paper_positions ADD COLUMN reduce_done INTEGER NOT NULL DEFAULT 0"),
            ("breakeven_active",
             "ALTER TABLE paper_positions ADD COLUMN breakeven_active INTEGER NOT NULL DEFAULT 0"),
            ("take_profit_done",
             "ALTER TABLE paper_positions ADD COLUMN take_profit_done INTEGER NOT NULL DEFAULT 0"),
            ("rescue_add_done",
             "ALTER TABLE paper_positions ADD COLUMN rescue_add_done INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in cols:
                conn.execute(ddl)
        account_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(paper_accounts)").fetchall()
        }
        if "last_seen_trade_id" not in account_cols:
            conn.execute(
                "ALTER TABLE paper_accounts "
                "ADD COLUMN last_seen_trade_id INTEGER NOT NULL DEFAULT 0"
            )
            today = business_date()
            conn.execute(
                """UPDATE paper_accounts
                   SET last_seen_trade_id = COALESCE((
                     SELECT MAX(id) FROM paper_trades
                     WHERE paper_trades.user_id = paper_accounts.user_id
                       AND paper_trades.trade_date < ?
                   ), 0)""",
                (today,),
            )


def _localize(value: datetime | None = None) -> datetime:
    moment = value or datetime.now(SHANGHAI)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=SHANGHAI)
    return moment.astimezone(SHANGHAI)


def business_date(now: datetime | None = None) -> str:
    return _localize(now).date().isoformat()


def _iso(now: datetime | None = None) -> str:
    return _localize(now).isoformat(timespec="seconds")


def _as_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _quote_price(quote) -> float | None:
    if not isinstance(quote, dict):
        return None
    return _as_float(quote.get("price"))


def _account_row(conn: sqlite3.Connection, user_id: int) -> dict | None:
    row = conn.execute(
        "SELECT user_id, initial_cash, cash, started_on, last_seen_trade_id, "
        "created_at, updated_at FROM paper_accounts WHERE user_id=?",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def ensure_account(
    user_id: int,
    *,
    initial_cash: float = INITIAL_CASH,
    started_on: str | None = None,
    now: datetime | None = None,
) -> dict:
    """幂等创建账户。页面首次访问、引擎首次启动都走这里。"""
    init_db()
    moment = _localize(now)
    start = started_on or moment.date().isoformat()
    stamp = _iso(moment)
    with get_conn() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO paper_accounts
               (user_id, initial_cash, cash, started_on, created_at, updated_at)
               VALUES (?,?,?,?,?,?)""",
            (user_id, float(initial_cash), float(initial_cash), start, stamp, stamp),
        )
        row = _account_row(conn, user_id)
    return row or {}


def start_existing_accounts(now: datetime | None = None) -> int:
    """启动时为已有用户开户，不要求先打开模拟页。

    这是“从今天开始跑”的起点：不回填历史 alert_events，避免旧规则污染样本。
    """
    init_db()
    start = business_date(now)
    stamp = _iso(now)
    created = 0
    with get_conn() as conn:
        try:
            users = conn.execute("SELECT id FROM users").fetchall()
        except sqlite3.OperationalError:
            return 0
        for row in users:
            cur = conn.execute(
                """INSERT OR IGNORE INTO paper_accounts
                   (user_id, initial_cash, cash, started_on, created_at, updated_at)
                   VALUES (?,?,?,?,?,?)""",
                (int(row["id"]), INITIAL_CASH, INITIAL_CASH, start, stamp, stamp),
            )
            created += max(cur.rowcount, 0)
    return created


def reset_account(user_id: int, *, now: datetime | None = None) -> dict:
    init_db()
    moment = _localize(now)
    stamp = _iso(moment)
    start = moment.date().isoformat()
    with get_conn() as conn:
        for table in (
            "paper_trades",
            "paper_decisions",
            "paper_positions",
            "paper_equity_snapshots",
            "paper_cooldowns",
            "paper_accounts",
        ):
            conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
        conn.execute(
            """INSERT INTO paper_accounts
               (user_id, initial_cash, cash, started_on, created_at, updated_at)
               VALUES (?,?,?,?,?,?)""",
            (user_id, INITIAL_CASH, INITIAL_CASH, start, stamp, stamp),
        )
    return ensure_account(user_id, now=moment)


def _positions(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT user_id, code, name, shares, avg_cost, last_price,
                  last_price_date, stop_price, reduce_price, buy_low, buy_high,
                  levels_updated_on, reduce_done, breakeven_active,
                  take_profit_done, rescue_add_done, opened_at, updated_at
           FROM paper_positions WHERE user_id=? AND shares>0 ORDER BY opened_at, code""",
        (user_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _bought_today(conn: sqlite3.Connection, user_id: int, trade_date: str) -> dict[str, int]:
    rows = conn.execute(
        """SELECT code, SUM(shares) AS shares FROM paper_trades
           WHERE user_id=? AND trade_date=? AND action IN ('open','add')
           GROUP BY code""",
        (user_id, trade_date),
    ).fetchall()
    return {str(row["code"]): int(row["shares"] or 0) for row in rows}


def _position_valuation(position: dict, quote=None) -> float:
    price = _quote_price(quote)
    if price is None:
        price = _as_float(position.get("last_price"))
    if price is None:
        price = _as_float(position.get("avg_cost")) or 0.0
    return price * int(position.get("shares") or 0)


def _account_equity(
    conn: sqlite3.Connection,
    user_id: int,
    quotes: dict | None = None,
) -> float:
    account = _account_row(conn, user_id)
    if not account:
        return 0.0
    quotes = quotes or {}
    return float(account["cash"]) + sum(
        _position_valuation(position, quotes.get(position["code"]))
        for position in _positions(conn, user_id)
    )


def _seen(
    conn: sqlite3.Connection,
    user_id: int,
    signal_key: str,
) -> bool:
    row = conn.execute(
        """SELECT 1 AS found FROM paper_trades WHERE user_id=? AND signal_key=?
           UNION ALL
           SELECT 1 AS found FROM paper_decisions WHERE user_id=? AND signal_key=?
           LIMIT 1""",
        (user_id, signal_key, user_id, signal_key),
    ).fetchone()
    return row is not None


def _next_trading_day(day: str) -> str:
    moment = date.fromisoformat(day) + timedelta(days=1)
    while moment.weekday() >= 5:
        moment += timedelta(days=1)
    return moment.isoformat()


def _cooldown_resume_on(day: str) -> str:
    """止损后至少再冷一个交易日：后天（跳过周末）才恢复。"""
    return _next_trading_day(_next_trading_day(day))


def _cooldown_row(
    conn: sqlite3.Connection,
    user_id: int,
    code: str,
    day: str,
) -> dict | None:
    row = conn.execute(
        """SELECT resume_on, reason FROM paper_cooldowns
           WHERE user_id=? AND code=?""",
        (user_id, code),
    ).fetchone()
    if row is None:
        return None
    if str(row["resume_on"]) <= day:
        conn.execute(
            "DELETE FROM paper_cooldowns WHERE user_id=? AND code=?",
            (user_id, code),
        )
        return None
    return dict(row)


def _set_cooldown(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    code: str,
    day: str,
    reason: str,
    now: datetime,
) -> str:
    resume_on = _cooldown_resume_on(day)
    stamp = _iso(now)
    conn.execute(
        """INSERT INTO paper_cooldowns (user_id, code, resume_on, reason, created_at)
           VALUES (?,?,?,?,?)
           ON CONFLICT(user_id, code) DO UPDATE SET
               resume_on=excluded.resume_on,
               reason=excluded.reason,
               created_at=excluded.created_at""",
        (user_id, code, resume_on, reason, stamp),
    )
    return resume_on


def _sold_today(
    conn: sqlite3.Connection,
    user_id: int,
    day: str,
    code: str,
) -> bool:
    row = conn.execute(
        """SELECT 1 FROM paper_trades
           WHERE user_id=? AND trade_date=? AND code=?
             AND action IN ('sell','reduce')
           LIMIT 1""",
        (user_id, day, code),
    ).fetchone()
    return row is not None


def _avoided_today(
    conn: sqlite3.Connection,
    user_id: int,
    day: str,
    code: str,
) -> str | None:
    row = conn.execute(
        """SELECT 1 FROM paper_decisions
           WHERE user_id=? AND trade_date=? AND code=?
             AND reason_code='skip_avoid'
           LIMIT 1""",
        (user_id, day, code),
    ).fetchone()
    if row is not None:
        return "今天已经跌破最后一道线，今天不再买"
    if _sold_today(conn, user_id, day, code):
        return "今天已经卖出或减仓过，今天不再买回"
    return None


def _today_buys(
    conn: sqlite3.Connection,
    user_id: int,
    day: str,
    code: str,
) -> int:
    row = conn.execute(
        """SELECT COUNT(*) AS n FROM paper_trades
           WHERE user_id=? AND trade_date=? AND code=?
             AND action IN ('open','add')""",
        (user_id, day, code),
    ).fetchone()
    return int(row["n"] or 0)


def _last_reduce_day(
    conn: sqlite3.Connection,
    user_id: int,
    code: str,
) -> str | None:
    row = conn.execute(
        """SELECT MAX(trade_date) AS day FROM paper_trades
           WHERE user_id=? AND code=? AND action='reduce'
             AND reason_code='reduce_break'""",
        (user_id, code),
    ).fetchone()
    return str(row["day"]) if row and row["day"] else None


def _plan_levels(
    conn: sqlite3.Connection,
    user_id: int,
    trade_date: str,
    code: str,
) -> dict:
    try:
        rows = conn.execute(
            """SELECT line, direction, price_level FROM alert_rules
               WHERE user_id=? AND trade_date=? AND code=?
                 AND (source IN ('journal','holding')
                      OR (source='manual' AND plan_managed=1))""",
            (user_id, trade_date, code),
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    stops = [
        float(row["price_level"]) for row in rows
        if row["line"] == "s2" and row["direction"] == "break_below"
    ]
    ma5s = [
        float(row["price_level"]) for row in rows
        if row["line"] == "ma5" and row["direction"] == "break_below"
    ]
    buy_lows = [
        float(row["price_level"]) for row in rows
        if row["line"] == "buy_zone" and row["direction"] == "touch"
    ]
    buy_highs = [
        float(row["price_level"]) for row in rows
        if row["line"] == "buy_zone" and row["direction"] == "cross_above"
    ]
    stop = max(stops) if stops else None
    reduce = max(ma5s) if ma5s else None
    if (stop is not None and reduce is not None
            and reduce <= stop * (1 + RISK_TOLERANCE)):
        reduce = None
    return {
        "stop_price": stop,
        "reduce_price": reduce,
        "buy_low": min(buy_lows) if buy_lows else None,
        "buy_high": max(buy_highs) if buy_highs else None,
    }


def _decision(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    trade_date: str,
    ts: str,
    code: str,
    name: str,
    action: str,
    reason_code: str,
    reason: str,
    price: float | None,
    signal_key: str,
    event_id: int | None = None,
    line: str | None = None,
    direction: str | None = None,
) -> dict:
    cur = conn.execute(
        """INSERT OR IGNORE INTO paper_decisions
           (user_id, trade_date, ts, code, name, event_id, line, direction,
            action, reason_code, reason, price, signal_key, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, trade_date, ts, code, name, event_id, line, direction,
         action, reason_code, reason, price, signal_key, ts),
    )
    if cur.rowcount == 0:
        return {"status": "duplicate", "decision": None}
    return {
        "status": "skip",
        "decision": {
            "action": action,
            "reason_code": reason_code,
            "reason": reason,
            "signal_key": signal_key,
        },
    }


def _avoid_rest_of_day(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    trade_date: str,
    ts: str,
    code: str,
    name: str,
    price: float,
    reason: str,
    event_id: int | None = None,
    line: str | None = None,
    direction: str | None = None,
) -> None:
    _decision(
        conn, user_id=user_id, trade_date=trade_date, ts=ts,
        code=code, name=name, action="skip",
        reason_code="skip_avoid", reason=reason,
        price=price,
        signal_key=f"risk:{trade_date}:{user_id}:{code}:avoid",
        event_id=event_id, line=line, direction=direction,
    )


def _insert_trade(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    trade_date: str,
    ts: str,
    code: str,
    name: str,
    action: str,
    reason_code: str,
    reason: str,
    signal_key: str,
    event_id: int | None,
    rule_id: int | None,
    line: str | None,
    direction: str | None,
    trigger_price: float,
    fill_price: float,
    shares: int,
    amount: float,
    fee: float,
    cash_after: float,
    position_after: int,
    avg_cost_after: float,
    realized_pnl: float,
) -> dict:
    cur = conn.execute(
        """INSERT INTO paper_trades (
               user_id, trade_date, ts, code, name, action, reason_code, reason,
               signal_key, event_id, rule_id, line, direction, trigger_price,
               fill_price, shares, amount, fee, cash_after, position_after,
               avg_cost_after, realized_pnl, created_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, trade_date, ts, code, name, action, reason_code, reason,
         signal_key, event_id, rule_id, line, direction, trigger_price,
         fill_price, shares, amount, fee, cash_after, position_after,
         avg_cost_after, realized_pnl, ts),
    )
    return {
        "status": "traded",
        "trade_id": int(cur.lastrowid),
        "action": action,
        "shares": shares,
        "fill_price": fill_price,
    }


def _max_buy_shares(price: float, cap: float, cash: float, code: str) -> int:
    """在金额上限与现金约束下取最大整手；手续费计入现金检查。"""
    lots = int(max(cap, 0.0) // (price * LOT_SIZE))
    while lots > 0:
        shares = lots * LOT_SIZE
        amount = price * shares
        fee = calc_fee(code, price, shares, "buy")
        if amount <= cap + 1e-6 and amount + fee <= cash + 1e-6:
            return shares
        lots -= 1
    return 0


def _buy(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    trade_date: str,
    ts: str,
    code: str,
    name: str,
    fill_price: float,
    trigger_price: float,
    reason_code: str,
    reason: str,
    signal_key: str,
    event_id: int | None,
    rule_id: int | None,
    line: str,
    direction: str,
    quotes: dict | None = None,
) -> dict:
    account = _account_row(conn, user_id)
    if not account:
        return {"status": "ignored"}
    position = conn.execute(
        "SELECT * FROM paper_positions WHERE user_id=? AND code=?",
        (user_id, code),
    ).fetchone()
    position_dict = dict(position) if position else None
    is_open = not position_dict or int(position_dict.get("shares") or 0) <= 0

    avoided = _avoided_today(conn, user_id, trade_date, code)
    if avoided:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_avoid", reason=avoided,
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )
    cooldown = _cooldown_row(conn, user_id, code, trade_date)
    if cooldown is not None:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_cooldown",
            reason=(
                f"止损后冷静 1 个交易日，"
                f"{str(cooldown['resume_on'])[5:]} 起恢复"
            ),
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    if is_open:
        held = conn.execute(
            "SELECT COUNT(*) AS n FROM paper_positions WHERE user_id=? AND shares>0",
            (user_id,),
        ).fetchone()
        if int(held["n"] or 0) >= MAX_POSITIONS:
            return _decision(
                conn, user_id=user_id, trade_date=trade_date, ts=ts,
                code=code, name=name, action="skip",
                reason_code="skip_max_positions",
                reason=f"已有 {MAX_POSITIONS} 只模拟持仓，不再开新仓",
                price=fill_price, signal_key=signal_key, event_id=event_id,
                line=line, direction=direction,
            )

    levels = _plan_levels(conn, user_id, trade_date, code)
    stored_stop = _as_float(position_dict.get("stop_price")) if position_dict else None
    position_cost = (
        _as_float(position_dict.get("avg_cost")) if position_dict else None
    )
    if (position_dict
            and int(position_dict.get("breakeven_active") or 0)
            and position_cost):
        stored_stop = max(
            [value for value in (stored_stop, position_cost)
             if value is not None]
        )
    plan_stop = _as_float(levels.get("stop_price"))
    stop = max(
        [value for value in (stored_stop, plan_stop) if value is not None],
        default=None,
    )
    if stop is None:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_no_stop",
            reason="这只股票没有最后一道线，不知道止损在哪，不买",
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )
    if fill_price <= stop:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_below_stop",
            reason=(
                f"现价 {fill_price:.2f} 已经跌破最后一道线 {stop:.2f}，不买"
            ),
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )
    stop_gap = fill_price / stop - 1
    if stop_gap < MIN_STOP_CUSHION:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_stop_too_close",
            reason=(
                f"买价离最后一道线只有 {stop_gap:.1%}，"
                f"不足 {MIN_STOP_CUSHION:.0%}，不买"
            ),
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    if _today_buys(conn, user_id, trade_date, code) >= 1:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_add_limit",
            reason="这只股票今天已经买过，今天不再加；明天再看",
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    mode = "open" if is_open else "add"
    add_kind = "建仓"
    rescue = False
    if not is_open:
        avg_cost = float(position_dict["avg_cost"])
        profitable = fill_price > avg_cost
        if not profitable:
            if int(position_dict.get("rescue_add_done") or 0):
                return _decision(
                    conn, user_id=user_id, trade_date=trade_date, ts=ts,
                    code=code, name=name, action="skip",
                    reason_code="skip_add_losing",
                    reason="亏损补仓已经用过；第一笔盈利后才再加",
                    price=fill_price, signal_key=signal_key, event_id=event_id,
                    line=line, direction=direction,
                )
            if fill_price > avg_cost * (1 - RESCUE_ADD_DRAWDOWN):
                return _decision(
                    conn, user_id=user_id, trade_date=trade_date, ts=ts,
                    code=code, name=name, action="skip",
                    reason_code="skip_add_losing",
                    reason=(
                        f"第一笔还没盈利；要补仓需比成本低 "
                        f"{RESCUE_ADD_DRAWDOWN:.0%}"
                    ),
                    price=fill_price, signal_key=signal_key, event_id=event_id,
                    line=line, direction=direction,
                )
            rescue = True
            add_kind = "亏损补仓（仅一次）"
        else:
            add_kind = "盈利加仓"

    valuation_quotes = dict(quotes or {})
    valuation_quotes[code] = {"price": trigger_price}
    equity = _account_equity(conn, user_id, valuation_quotes)
    target = equity * (OPEN_RATIO if is_open else ADD_RATIO)
    current_price = (
        _quote_price(valuation_quotes.get(code))
        or _as_float(position_dict.get("last_price"))
        or _as_float(position_dict.get("avg_cost"))
        or fill_price
    ) if position_dict else fill_price
    current_value = int(position_dict["shares"]) * current_price if position_dict else 0.0
    max_value = equity * MAX_POSITION_RATIO
    room = max(max_value - current_value, 0.0)
    cash = float(account["cash"])
    reserve = equity * MIN_CASH_RATIO
    available_cash = max(cash - reserve, 0.0)
    cap = min(target, room, available_cash)
    if room <= 0:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_max_weight",
            reason=f"单只股票已达到总资产的 {MAX_POSITION_RATIO:.0%} 上限",
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )
    if available_cash <= 0:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_cash_reserve",
            reason=f"要保留总资产的 {MIN_CASH_RATIO:.0%} 现金，当前没有可买额度",
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    shares = _max_buy_shares(
        fill_price, cap, available_cash, code)
    if shares <= 0:
        one_lot = fill_price * LOT_SIZE
        if room < one_lot:
            reason_code = "skip_max_weight"
            reason = "剩余仓位不到一手"
        elif available_cash < one_lot:
            reason_code = "skip_cash_reserve"
            reason = f"保留 {MIN_CASH_RATIO:.0%} 现金后，剩余现金不足一手"
        else:
            reason_code = "skip_lot"
            reason = "按 100 股一手买不进"
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code=reason_code, reason=reason,
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    amount = round(fill_price * shares, 2)
    fee = calc_fee(code, fill_price, shares, "buy")
    cash_after = round(float(account["cash"]) - amount - fee, 2)
    old_shares = int(position_dict["shares"]) if position_dict else 0
    old_cost = float(position_dict["avg_cost"]) if position_dict else 0.0
    position_after = old_shares + shares
    avg_cost_after = round(
        (old_cost * old_shares + amount + fee) / position_after, 4)
    stamp = ts
    conn.execute(
        """INSERT INTO paper_positions (
               user_id, code, name, shares, avg_cost, last_price, last_price_date,
               stop_price, reduce_price, buy_low, buy_high, levels_updated_on,
               opened_at, updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(user_id, code) DO UPDATE SET
               name=excluded.name,
               shares=excluded.shares,
               avg_cost=excluded.avg_cost,
               last_price=excluded.last_price,
               last_price_date=excluded.last_price_date,
               stop_price=CASE
                   WHEN excluded.stop_price IS NULL THEN paper_positions.stop_price
                   WHEN paper_positions.stop_price IS NULL THEN excluded.stop_price
                   ELSE MAX(excluded.stop_price, paper_positions.stop_price)
               END,
               reduce_price=COALESCE(excluded.reduce_price, paper_positions.reduce_price),
               buy_low=COALESCE(excluded.buy_low, paper_positions.buy_low),
               buy_high=COALESCE(excluded.buy_high, paper_positions.buy_high),
               levels_updated_on=COALESCE(excluded.levels_updated_on,
                                          paper_positions.levels_updated_on),
               updated_at=excluded.updated_at""",
        (user_id, code, name, position_after, avg_cost_after, fill_price,
         trade_date, levels["stop_price"], levels["reduce_price"],
         levels["buy_low"], levels["buy_high"],
         trade_date if levels["stop_price"] is not None else None,
         stamp, stamp),
    )
    if is_open:
        conn.execute(
            """UPDATE paper_positions
               SET opened_at=?, reduce_done=0, breakeven_active=0,
                   take_profit_done=0, rescue_add_done=0
               WHERE user_id=? AND code=?""",
            (stamp, user_id, code),
        )
    elif rescue:
        conn.execute(
            """UPDATE paper_positions
               SET rescue_add_done=1
               WHERE user_id=? AND code=?""",
            (user_id, code),
        )
    conn.execute(
        "UPDATE paper_accounts SET cash=?, updated_at=? WHERE user_id=?",
        (cash_after, stamp, user_id),
    )
    conn.execute(
        "DELETE FROM paper_cooldowns WHERE user_id=? AND code=?",
        (user_id, code),
    )
    final_reason = f"{add_kind}：{reason}；买价离最后一道线 {stop_gap:.1%}"
    result = _insert_trade(
        conn, user_id=user_id, trade_date=trade_date, ts=ts,
        code=code, name=name, action=mode, reason_code=reason_code,
        reason=final_reason, signal_key=signal_key, event_id=event_id,
        rule_id=rule_id, line=line, direction=direction,
        trigger_price=trigger_price, fill_price=fill_price, shares=shares,
        amount=amount, fee=fee, cash_after=cash_after,
        position_after=position_after, avg_cost_after=avg_cost_after,
        realized_pnl=0.0,
    )
    logger.info(
        "模拟操盘：%s %s %s %d 股 @ %.3f，现金 %.2f",
        code, name, ACTION_LABELS[mode], shares, fill_price, cash_after)
    return result


def _sell(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    trade_date: str,
    ts: str,
    now: datetime,
    code: str,
    name: str,
    fill_price: float,
    trigger_price: float,
    reason_code: str,
    reason: str,
    signal_key: str,
    event_id: int | None,
    rule_id: int | None,
    line: str | None,
    direction: str | None,
    shares: int | None = None,
) -> dict:
    account = _account_row(conn, user_id)
    position = conn.execute(
        "SELECT * FROM paper_positions WHERE user_id=? AND code=?",
        (user_id, code),
    ).fetchone()
    if not account or not position or int(position["shares"] or 0) <= 0:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_no_position", reason="模拟账户没有这只股票的持仓",
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    bought = _bought_today(conn, user_id, trade_date).get(code, 0)
    sellable = max(int(position["shares"]) - bought, 0)
    if sellable <= 0:
        return _decision(
            conn, user_id=user_id, trade_date=trade_date, ts=ts,
            code=code, name=name, action="skip",
            reason_code="skip_t1",
            reason=f"今日买入的 {bought} 股需 T+1，今天不能卖",
            price=fill_price, signal_key=signal_key, event_id=event_id,
            line=line, direction=direction,
        )

    if shares is None:
        shares = sellable
    shares = min(max(int(shares), 1), sellable)
    amount = round(fill_price * shares, 2)
    fee = calc_fee(code, fill_price, shares, "sell")
    cash_after = round(float(account["cash"]) + amount - fee, 2)
    old_shares = int(position["shares"])
    position_after = old_shares - shares
    avg_cost = float(position["avg_cost"])
    realized = round((fill_price - avg_cost) * shares - fee, 2)
    action = "sell" if position_after == 0 else "reduce"
    adjusted_reason = reason
    if shares < sellable:
        action = "reduce"
        adjusted_reason += f"；本次卖出 {shares} 股"
    if position_after == 0:
        conn.execute(
            "DELETE FROM paper_positions WHERE user_id=? AND code=?",
            (user_id, code),
        )
    else:
        conn.execute(
            """UPDATE paper_positions
               SET shares=?, last_price=?, last_price_date=?, updated_at=?
               WHERE user_id=? AND code=?""",
            (position_after, fill_price, trade_date, ts, user_id, code),
        )
        if reason_code == "reduce_break":
            conn.execute(
                """UPDATE paper_positions SET reduce_done=1, updated_at=?
                   WHERE user_id=? AND code=?""",
                (ts, user_id, code),
            )
        elif reason_code == "take_profit":
            conn.execute(
                """UPDATE paper_positions SET take_profit_done=1, updated_at=?
                   WHERE user_id=? AND code=?""",
                (ts, user_id, code),
            )
    if reason_code in ("stop_break", "breakeven_stop"):
        resume_on = _set_cooldown(
            conn, user_id=user_id, code=code, day=trade_date,
            reason="止损后冷静一天", now=now,
        )
        adjusted_reason += f"；冷静到 {resume_on[5:]}"
    conn.execute(
        "UPDATE paper_accounts SET cash=?, updated_at=? WHERE user_id=?",
        (cash_after, ts, user_id),
    )
    result = _insert_trade(
        conn, user_id=user_id, trade_date=trade_date, ts=ts,
        code=code, name=name, action=action, reason_code=reason_code,
        reason=adjusted_reason, signal_key=signal_key, event_id=event_id,
        rule_id=rule_id, line=line, direction=direction,
        trigger_price=trigger_price, fill_price=fill_price, shares=shares,
        amount=amount, fee=fee, cash_after=cash_after,
        position_after=position_after,
        avg_cost_after=0.0 if position_after == 0 else avg_cost,
        realized_pnl=realized,
    )
    logger.info(
        "模拟操盘：%s %s %s %d 股 @ %.3f，已实现 %.2f，现金 %.2f",
        code, name, ACTION_LABELS[action], shares, fill_price, realized, cash_after)
    return result


def on_alert_event(
    *,
    user_id: int,
    trade_date: str,
    code: str,
    name: str,
    line: str,
    direction: str,
    role: str,
    action_kind: str,
    price_level: float,
    trigger_price: float | None,
    event_id: int,
    rule_id: int | None,
    now: datetime | None = None,
    quote: dict | None = None,
    quotes: dict | None = None,
) -> dict:
    """消费一条已确认的计划价格信号；同一 event_id 永远只成交一次。

    观察池和持仓自动线都只提供价格线；真实持仓的数量、成本和 T+1 不参与模拟。
    """
    if role not in ("journal", "holding"):
        return {"status": "ignored", "reason": "non_price_signal"}
    level = _as_float(price_level)
    trigger = _as_float(trigger_price) or level
    if level is None or trigger is None:
        return {"status": "ignored", "reason": "bad_price"}

    init_db()
    ensure_account(user_id, now=now)
    moment = _localize(now)
    ts = _iso(moment)
    day = trade_date or moment.date().isoformat()
    signal_key = f"evt:{event_id}"

    with get_conn() as conn:
        if _seen(conn, user_id, signal_key):
            return {"status": "duplicate"}
        if line in ("s1", "buy_zone") and direction == "touch":
            label = "第一买点" if line == "s1" else "买入区间下沿"
            reason_code = "entry_s1" if line == "s1" else "entry_zone"
            return _buy(
                conn, user_id=user_id, trade_date=day, ts=ts, code=code,
                name=name, fill_price=level, trigger_price=trigger,
                reason_code=reason_code,
                reason=f"回踩{label} {level:.2f}，按目标价模拟成交",
                signal_key=signal_key, event_id=event_id, rule_id=rule_id,
                line=line, direction=direction,
                quotes=quotes,
            )
        if line == "s2" and direction == "break_below":
            position = conn.execute(
                "SELECT 1 FROM paper_positions WHERE user_id=? AND code=? AND shares>0",
                (user_id, code),
            ).fetchone()
            if not position:
                if _sold_today(conn, user_id, day, code):
                    return _decision(
                        conn, user_id=user_id, trade_date=day, ts=ts,
                        code=code, name=name, action="skip",
                        reason_code="skip_no_position",
                        reason="今天已经卖出或减仓过，当前没有可卖持仓",
                        price=trigger, signal_key=signal_key, event_id=event_id,
                        line=line, direction=direction,
                    )
                return _decision(
                    conn, user_id=user_id, trade_date=day, ts=ts,
                    code=code, name=name, action="skip",
                    reason_code="skip_avoid",
                    reason=f"跌破最后一道线 {level:.2f}，没有持仓，今天别碰",
                    price=trigger, signal_key=signal_key, event_id=event_id,
                    line=line, direction=direction,
                )
            result = _sell(
                conn, user_id=user_id, trade_date=day, ts=ts, now=moment,
                code=code,
                name=name, fill_price=trigger, trigger_price=trigger,
                reason_code="stop_break",
                reason=f"跌破最后一道线 {level:.2f}，按现价模拟卖出",
                signal_key=signal_key, event_id=event_id, rule_id=rule_id,
                line=line, direction=direction,
            )
            if (result.get("status") == "skip"
                    and (result.get("decision") or {}).get("reason_code")
                    == "skip_t1"):
                _avoid_rest_of_day(
                    conn, user_id=user_id, trade_date=day, ts=ts,
                    code=code, name=name, price=trigger,
                    reason="今天已经跌破最后一道线，今天不再买",
                    event_id=event_id, line=line, direction=direction,
                )
            return result
    return {"status": "ignored", "reason": f"{line}:{direction}:{action_kind}"}


def position_codes(user_id: int | None = None) -> list[str]:
    init_db()
    sql = "SELECT DISTINCT code FROM paper_positions WHERE shares>0"
    params: tuple = ()
    if user_id is not None:
        sql += " AND user_id=?"
        params = (user_id,)
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return sorted(str(row["code"]) for row in rows)


def evaluate_positions(
    trade_date: str,
    quotes: dict,
    *,
    now: datetime | None = None,
) -> int:
    """按模拟账户自己的风险线检查持仓。

    止损当天只尝试一次；减仓按“本波一次、站回减仓线后重置”执行；
    止盈对同一笔持仓只做一次。
    """
    init_db()
    moment = _localize(now)
    ts = _iso(moment)
    actions = 0
    with get_conn() as conn:
        positions = conn.execute(
            """SELECT * FROM paper_positions WHERE shares>0
               ORDER BY user_id, code"""
        ).fetchall()
        for position in positions:
            code = str(position["code"])
            quote = quotes.get(code)
            price = _quote_price(quote)
            if price is None:
                continue
            conn.execute(
                """UPDATE paper_positions
                   SET last_price=?, last_price_date=?, updated_at=?
                   WHERE user_id=? AND code=?""",
                (price, trade_date, ts, position["user_id"], code),
            )
            user_id = int(position["user_id"])
            stop = _as_float(position["stop_price"])
            reduce = _as_float(position["reduce_price"])
            avg_cost = float(position["avg_cost"] or 0.0)
            breakeven_active = int(position["breakeven_active"] or 0)
            reduce_done = int(position["reduce_done"] or 0)
            take_profit_done = int(position["take_profit_done"] or 0)

            if (not breakeven_active and avg_cost > 0
                    and price >= avg_cost * (1 + BREAKEVEN_TRIGGER)):
                conn.execute(
                    """UPDATE paper_positions SET breakeven_active=1, updated_at=?
                       WHERE user_id=? AND code=?""",
                    (ts, user_id, code),
                )
                breakeven_active = 1

            stop_code = stop_reason = None
            if stop is not None and price <= stop * (1 - RISK_TOLERANCE):
                stop_code = "stop_break"
                stop_reason = f"跌破模拟账户最后一道线 {stop:.2f}"
            elif (breakeven_active and avg_cost > 0
                  and price <= avg_cost * (1 - RISK_TOLERANCE)):
                stop_code = "breakeven_stop"
                stop_reason = f"跌破保本线（成本价 {avg_cost:.2f}）"
            if stop_code:
                signal_key = f"risk:{trade_date}:{user_id}:{code}:sell"
                if _seen(conn, user_id, signal_key):
                    continue
                result = _sell(
                    conn, user_id=user_id, trade_date=trade_date, ts=ts,
                    now=moment, code=code, name=str(position["name"] or code),
                    fill_price=price, trigger_price=price,
                    reason_code=stop_code, reason=stop_reason,
                    signal_key=signal_key, event_id=None, rule_id=None,
                    line="stop", direction="break_below",
                )
                if (result.get("status") == "skip"
                        and (result.get("decision") or {}).get("reason_code")
                        == "skip_t1"):
                    _avoid_rest_of_day(
                        conn, user_id=user_id, trade_date=trade_date, ts=ts,
                        code=code, name=str(position["name"] or code),
                        price=price,
                        reason="今天已经跌破最后一道线，今天不再买",
                        line="stop", direction="break_below",
                    )
                if result.get("status") in ("traded", "skip"):
                    actions += 1
                continue

            if (not take_profit_done and avg_cost > 0
                    and price >= avg_cost * (1 + TAKE_PROFIT_TRIGGER)):
                signal_key = (
                    f"risk:{trade_date}:{user_id}:{code}:take_profit"
                )
                if not _seen(conn, user_id, signal_key):
                    bought = _bought_today(conn, user_id, trade_date).get(code, 0)
                    sellable = max(int(position["shares"]) - bought, 0)
                    qty = int(sellable * TAKE_PROFIT_RATIO // LOT_SIZE) * LOT_SIZE
                    if qty <= 0:
                        qty = max(sellable, 1)
                    result = _sell(
                        conn, user_id=user_id, trade_date=trade_date, ts=ts,
                        now=moment, code=code,
                        name=str(position["name"] or code),
                        fill_price=price, trigger_price=price,
                        reason_code="take_profit",
                        reason=(
                            f"浮盈达到 {TAKE_PROFIT_TRIGGER:.0%}，"
                            "卖出一半锁定利润"
                        ),
                        signal_key=signal_key, event_id=None, rule_id=None,
                        line="take_profit", direction="take_profit",
                        shares=qty,
                    )
                    if result.get("status") in ("traded", "skip"):
                        actions += 1
                    continue

            if reduce_done:
                last_reduce = _last_reduce_day(conn, user_id, code)
                if (reduce is not None
                        and price >= reduce * (1 + RISK_TOLERANCE)
                        and (last_reduce is None or last_reduce < trade_date)):
                    conn.execute(
                        """UPDATE paper_positions SET reduce_done=0, updated_at=?
                           WHERE user_id=? AND code=?""",
                        (ts, user_id, code),
                    )
                    reduce_done = 0
                else:
                    continue
            if (reduce is None
                    or price > reduce * (1 - RISK_TOLERANCE)):
                continue
            signal_key = f"risk:{trade_date}:{user_id}:{code}:reduce"
            if _seen(conn, user_id, signal_key):
                continue
            bought = _bought_today(conn, user_id, trade_date).get(code, 0)
            sellable = max(int(position["shares"]) - bought, 0)
            qty = int(sellable * REDUCE_RATIO // LOT_SIZE) * LOT_SIZE
            if qty <= 0:
                qty = max(sellable, 1)
            result = _sell(
                conn, user_id=user_id, trade_date=trade_date, ts=ts,
                now=moment, code=code, name=str(position["name"] or code),
                fill_price=price, trigger_price=price,
                reason_code="reduce_break",
                reason=f"跌破模拟账户减仓线 {reduce:.2f}；本波只减一次",
                signal_key=signal_key, event_id=None, rule_id=None,
                line="reduce", direction="break_below", shares=qty,
            )
            if result.get("status") in ("traded", "skip"):
                actions += 1
    return actions


def refresh_position_levels(
    trade_date: str,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
    levels_fn=None,
) -> int:
    """每日为模拟持仓重算最后一道线与减仓线，不写入真实 alert_rules。"""
    init_db()
    moment = _localize(now)
    if levels_fn is None:
        from services.alerts import suggest_levels as levels_fn  # noqa: PLC0415
    sql = (
        "SELECT user_id, code, stop_price, reduce_price, buy_low, buy_high "
        "FROM paper_positions WHERE shares>0"
    )
    params: tuple = ()
    if user_id is not None:
        sql += " AND user_id=?"
        params = (user_id,)
    cache: dict[str, dict] = {}
    updated = 0
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
        for row in rows:
            code = str(row["code"])
            existing_stop = _as_float(row["stop_price"])
            existing_reduce = _as_float(row["reduce_price"])
            existing_buy_low = _as_float(row["buy_low"])
            existing_buy_high = _as_float(row["buy_high"])
            result = cache.get(code)
            if result is None:
                try:
                    result = levels_fn(code, now=moment)
                except TypeError:
                    result = levels_fn(code)
                except Exception:
                    logger.warning("模拟线位：%s 日K计算失败", code, exc_info=True)
                    result = {"ok": False}
                cache[code] = result
            stop = reduce = buy_low = buy_high = None
            if isinstance(result, dict) and result.get("ok"):
                new_stop = _as_float(result.get("s2"))
                if new_stop is None:
                    stop = existing_stop
                elif existing_stop is None:
                    stop = new_stop
                else:
                    stop = max(existing_stop, new_stop)
                ma5 = _as_float(result.get("ma5"))
                if ma5 is None:
                    reduce = existing_reduce
                elif (stop is not None
                      and ma5 > stop * (1 + RISK_TOLERANCE)):
                    reduce = ma5
                else:
                    reduce = None
                zone = result.get("buy_zone")
                zone_low = zone_high = None
                if isinstance(zone, (list, tuple)) and len(zone) == 2:
                    zone_low = _as_float(zone[0])
                    zone_high = _as_float(zone[1])
                if zone_low is not None and zone_high is not None:
                    buy_low, buy_high = sorted((zone_low, zone_high))
            else:
                fallback = _plan_levels(
                    conn, int(row["user_id"]), trade_date, code)
                new_stop = fallback["stop_price"]
                if new_stop is None:
                    stop = existing_stop
                elif existing_stop is None:
                    stop = new_stop
                else:
                    stop = max(existing_stop, new_stop)
                reduce = (
                    fallback["reduce_price"]
                    if fallback["reduce_price"] is not None
                    else existing_reduce
                )
                buy_low = fallback["buy_low"] or existing_buy_low
                buy_high = fallback["buy_high"] or existing_buy_high
            buy_low = buy_low or existing_buy_low
            buy_high = buy_high or existing_buy_high
            if (stop is None and reduce is None
                    and buy_low is None and buy_high is None):
                continue
            conn.execute(
                """UPDATE paper_positions
                   SET stop_price=?, reduce_price=?, buy_low=?, buy_high=?,
                       levels_updated_on=?, updated_at=?
                   WHERE user_id=? AND code=?""",
                (stop, reduce, buy_low, buy_high, trade_date, _iso(moment),
                 int(row["user_id"]), code),
            )
            updated += 1
    return updated


def capture_all_snapshots(
    trade_date: str,
    quotes: dict | None = None,
    *,
    now: datetime | None = None,
) -> int:
    """按当日最新价格覆盖当天净值快照，供资金曲线使用。"""
    init_db()
    quotes = quotes or {}
    ts = _iso(now)
    count = 0
    with get_conn() as conn:
        accounts = conn.execute(
            "SELECT user_id, cash, started_on FROM paper_accounts"
        ).fetchall()
        for account in accounts:
            if str(account["started_on"]) > trade_date:
                continue
            positions = _positions(conn, int(account["user_id"]))
            market_value = sum(
                _position_valuation(position, quotes.get(position["code"]))
                for position in positions
            )
            equity = round(float(account["cash"]) + market_value, 2)
            conn.execute(
                """INSERT INTO paper_equity_snapshots
                   (user_id, trade_date, ts, cash, market_value, equity, position_count)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(user_id, trade_date) DO UPDATE SET
                       ts=excluded.ts,
                       cash=excluded.cash,
                       market_value=excluded.market_value,
                       equity=excluded.equity,
                       position_count=excluded.position_count""",
                (int(account["user_id"]), trade_date, ts,
                 round(float(account["cash"]), 2), round(market_value, 2),
                 equity, len(positions)),
            )
            count += 1
    return count


def list_positions(
    user_id: int,
    *,
    quotes: dict | None = None,
    trade_date: str | None = None,
    now: datetime | None = None,
) -> list[dict]:
    ensure_account(user_id, now=now)
    day = trade_date or business_date(now)
    quotes = quotes or {}
    with get_conn() as conn:
        positions = _positions(conn, user_id)
        bought = _bought_today(conn, user_id, day)
    rows: list[dict] = []
    for position in positions:
        code = str(position["code"])
        shares = int(position["shares"])
        locked = min(shares, bought.get(code, 0))
        sellable = max(shares - locked, 0)
        price = _quote_price(quotes.get(code))
        if price is None:
            price = _as_float(position.get("last_price"))
        if price is None:
            price = float(position["avg_cost"])
        market_value = round(price * shares, 2)
        cost_value = position["avg_cost"] * shares
        pnl = market_value - cost_value
        avg_cost = float(position["avg_cost"] or 0.0)
        stop = _as_float(position.get("stop_price"))
        breakeven_active = int(position.get("breakeven_active") or 0)
        effective_stop = stop
        if breakeven_active and avg_cost > 0:
            effective_stop = max(
                [value for value in (stop, avg_cost) if value is not None]
            )
        stop_gap_pct = (
            round((price / effective_stop - 1) * 100, 2)
            if effective_stop else None
        )
        rows.append({
            **position,
            "price": round(price, 3),
            "market_value": market_value,
            "cost_value": round(cost_value, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round((price / avg_cost - 1) * 100, 2)
            if avg_cost else 0.0,
            "sellable_shares": sellable,
            "locked_shares": locked,
            "t1_locked": locked > 0,
            "effective_stop": round(effective_stop, 4)
            if effective_stop else None,
            "stop_gap_pct": stop_gap_pct,
            "breakeven_trigger_price": round(
                avg_cost * (1 + BREAKEVEN_TRIGGER), 2) if avg_cost else None,
            "take_profit_price": round(
                avg_cost * (1 + TAKE_PROFIT_TRIGGER), 2) if avg_cost else None,
        })
    return rows


def summary(
    user_id: int,
    *,
    quotes: dict | None = None,
    now: datetime | None = None,
) -> dict:
    account = ensure_account(user_id, now=now)
    day = business_date(now)
    positions = list_positions(user_id, quotes=quotes, trade_date=day, now=now)
    market_value = round(sum(row["market_value"] for row in positions), 2)
    cash = round(float(account["cash"]), 2)
    equity = round(cash + market_value, 2)
    with get_conn() as conn:
        previous = conn.execute(
            """SELECT trade_date, equity FROM paper_equity_snapshots
               WHERE user_id=? AND trade_date<? ORDER BY trade_date DESC LIMIT 1""",
            (user_id, day),
        ).fetchone()
        stats = conn.execute(
            """SELECT COUNT(*) AS trades, COALESCE(SUM(realized_pnl),0) AS realized
               FROM paper_trades WHERE user_id=?""",
            (user_id,),
        ).fetchone()
    baseline = (
        float(previous["equity"]) if previous
        else float(account["initial_cash"])
    )
    today_pnl = round(equity - baseline, 2)
    cash_reserve = round(equity * MIN_CASH_RATIO, 2)
    cash_available = round(max(cash - cash_reserve, 0.0), 2)
    return {
        "initial_cash": round(float(account["initial_cash"]), 2),
        "cash": cash,
        "cash_reserve": cash_reserve,
        "cash_available": cash_available,
        "invested_ratio": round(market_value / equity * 100, 2)
        if equity else 0.0,
        "market_value": market_value,
        "equity": equity,
        "total_pnl": round(equity - float(account["initial_cash"]), 2),
        "total_pnl_pct": round(
            (equity / float(account["initial_cash"]) - 1) * 100, 2
        ) if account["initial_cash"] else 0.0,
        "today_pnl": today_pnl,
        "today_pnl_pct": round(today_pnl / baseline * 100, 2)
        if baseline else 0.0,
        "today_basis": str(previous["trade_date"]) if previous
        else str(account["started_on"]),
        "today_basis_type": "snapshot" if previous else "initial",
        "realized_pnl": round(float(stats["realized"] or 0), 2),
        "trade_count": int(stats["trades"] or 0),
        "position_count": len(positions),
        "started_on": account["started_on"],
    }


def _format_trade(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["action_label"] = ACTION_LABELS.get(item["action"], item["action"])
    return item


def list_trades(
    user_id: int,
    *,
    code: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[dict]:
    ensure_account(user_id)
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    sql = "SELECT * FROM paper_trades WHERE user_id=?"
    params: list = [user_id]
    if code:
        sql += " AND code=?"
        params.append(code)
    sql += " ORDER BY trade_date DESC, id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_format_trade(row) for row in rows]


def get_notifications(
    user_id: int,
    *,
    trade_date: str | None = None,
    now: datetime | None = None,
    unread_limit: int = 20,
    today_limit: int = 50,
) -> dict:
    """读取模拟成交提醒快照（纯本地 SQLite 查询，不外呼行情）。"""
    account = ensure_account(user_id, now=now)
    day = trade_date or business_date(now)
    last_seen = int(account.get("last_seen_trade_id") or 0)
    unread_limit = max(1, min(int(unread_limit), 100))
    today_limit = max(1, min(int(today_limit), 200))
    with get_conn() as conn:
        latest_row = conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id "
            "FROM paper_trades WHERE user_id=?",
            (user_id,),
        ).fetchone()
        latest_id = int(latest_row["max_id"] or 0) if latest_row else 0
        unread_count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM paper_trades WHERE user_id=? AND id>?",
            (user_id, last_seen),
        ).fetchone()
        unread_count = int(unread_count_row["cnt"] or 0) if unread_count_row else 0
        unread_rows = conn.execute(
            "SELECT * FROM paper_trades WHERE user_id=? AND id>? "
            "ORDER BY id DESC LIMIT ?",
            (user_id, last_seen, unread_limit),
        ).fetchall()
        today_count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM paper_trades "
            "WHERE user_id=? AND trade_date=?",
            (user_id, day),
        ).fetchone()
        today_count = int(today_count_row["cnt"] or 0) if today_count_row else 0
        today_rows = conn.execute(
            "SELECT * FROM paper_trades WHERE user_id=? AND trade_date=? "
            "ORDER BY id DESC LIMIT ?",
            (user_id, day, today_limit),
        ).fetchall()
    return {
        "date": day,
        "last_seen_trade_id": last_seen,
        "latest_trade_id": latest_id,
        "unread_count": unread_count,
        "unread_trades": [_format_trade(row) for row in unread_rows],
        "today_count": today_count,
        "today_trades": [_format_trade(row) for row in today_rows],
    }


def ack_notifications(
    user_id: int,
    *,
    up_to_id: int | None = None,
    now: datetime | None = None,
) -> dict:
    """单调推进模拟成交已读游标，并返回最新提醒快照。"""
    ensure_account(user_id, now=now)
    stamp = _iso(now)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id "
            "FROM paper_trades WHERE user_id=?",
            (user_id,),
        ).fetchone()
        max_id = int(row["max_id"] or 0) if row else 0
        target = (
            max_id
            if up_to_id is None
            else min(max(int(up_to_id), 0), max_id)
        )
        conn.execute(
            """UPDATE paper_accounts
               SET last_seen_trade_id = CASE
                     WHEN last_seen_trade_id > ? THEN last_seen_trade_id
                     ELSE ?
                   END,
                   updated_at = ?
               WHERE user_id = ?""",
            (target, target, stamp, user_id),
        )
    return get_notifications(user_id, now=now)


def list_decisions(
    user_id: int,
    *,
    code: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[dict]:
    ensure_account(user_id)
    limit = max(1, min(int(limit), 1000))
    offset = max(0, int(offset))
    sql = "SELECT * FROM paper_decisions WHERE user_id=?"
    params: list = [user_id]
    if code:
        sql += " AND code=?"
        params.append(code)
    sql += " ORDER BY trade_date DESC, id DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["action_label"] = DECISION_LABELS.get(
            item["reason_code"], item["action"])
        result.append(item)
    return result


def equity_history(user_id: int, *, limit: int = 365) -> list[dict]:
    ensure_account(user_id)
    limit = max(1, min(int(limit), 2000))
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT trade_date, ts, cash, market_value, equity, position_count
               FROM paper_equity_snapshots WHERE user_id=?
               ORDER BY trade_date DESC LIMIT ?""",
            (user_id, limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def strategy() -> dict:
    return {
        "initial_cash": INITIAL_CASH,
        "open_ratio": OPEN_RATIO,
        "add_ratio": ADD_RATIO,
        "max_position_ratio": MAX_POSITION_RATIO,
        "max_positions": MAX_POSITIONS,
        "reduce_ratio": REDUCE_RATIO,
        "lot_size": LOT_SIZE,
        "min_cash_ratio": MIN_CASH_RATIO,
        "min_stop_cushion": MIN_STOP_CUSHION,
        "rescue_add_drawdown": RESCUE_ADD_DRAWDOWN,
        "breakeven_trigger": BREAKEVEN_TRIGGER,
        "take_profit_trigger": TAKE_PROFIT_TRIGGER,
        "take_profit_ratio": TAKE_PROFIT_RATIO,
        "t1": True,
        "buy_fill": "按触发到的目标线价成交",
        "sell_fill": "按触发时现价成交",
        "fee": "佣金万2（最低5元）、卖出印花税万5、沪市过户费万0.1",
        "add_rule": (
            "同一只股票每天只买一次；盈利才加；亏损最多补一次，"
            "且比成本低 3%、离最后一道线至少 2%"
        ),
        "stop_rule": (
            "最后一道线只上移不下移；跌破后卖出全部可卖；当天不再买回；"
            "止损后冷静 1 个交易日"
        ),
        "trend_rule": (
            "跌破减仓线只减一次；同一交易日不重复减；"
            "下一交易日重新站上减仓线后，下一次跌破才会再减"
        ),
        "signal_source": (
            "观察池 + 持仓自动线的价格线（第一买点、买入区间下沿、"
            "最后一道线）；不跟随真实持仓数量"
        ),
    }
