"""智能盯盘预警 — 规则/事件表、journal 观察池同步桥、只读查询（M1）
与盘中引擎/状态机（M2）。

数据流：收盘日报观察池（REPORTS_DIR/journal/{date}.json，T 日 15:10 落盘、
供 T+1 使用）→ sync_journal_rules(trade_date) 事务内全量替换当日
source='journal' 规则 → 引擎（交易时段 5s tick）批量拉腾讯快照 →
判定纯函数 + 状态机 → alert_events 落库 → tick 末 Bark 推送（M3：同 tick
同股合并、跨 tick 60s 冷却、单股单日 3 条上限；持仓的减仓/卖出提醒
不受冷却与上限约束）→ /api/alerts/*。

判定逻辑全部是纯函数（规则 + 快照/分时 → 动作，时间可注入），引擎循环
MonitorEngine 只做 IO 编排且时钟/行情/同步/睡眠均可注入 —— 这是
tests/test_alerts_engine.py 用假时钟离线跑全状态机的关键边界。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from cache import ttl_cache
from config import REPORTS_DIR, TTL_ALERTS, TTL_SLOW
from services import alert_settings, astock, bark, db, portfolio

logger = logging.getLogger(__name__)

# 线位默认容差 0.25%（与 journal 线位一致）；自设规则上限 5%，
# 再宽带子失去意义。放在 _LINE_DEFAULTS 前，供模块级纯函数默认参数引用。
DEFAULT_TOLERANCE = 0.0025
MAX_TOLERANCE = 0.05

# 线型 → (默认方向, 确认口径)，见 design.md 线型表。
# 买入区间拆成两条：下沿 touch / 上沿 cross_above，均 minute 确认。
_LINE_DEFAULTS = {
    "s1": ("touch", "minute"),
    "s2": ("break_below", "tick"),
    "ma5": ("break_below", "tick"),
}

# V2 涨跌幅线（line='pct'）：price_level 存阈值百分数（3.0 = 3%，恒正，
# 方向定符号）；confirm 恒 tick（涨跌幅是持续条件，分钟确认无意义）；
# 容差不适用（阈值精确判定）；不参与"距下一线"（阈值与价位不可比）。
PCT_MAX_LEVEL = 100.0

# 收盘 journal：{date}.json；排除 {date}-morning.json 财经早报。
# 可带 -HHMM 重生成后缀（日报配置 6b：重生成不覆盖、另存 {date}-HHMM.json）。
_JOURNAL_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-(\d{4}))?\.json$")


@dataclass(frozen=True)
class RuleDraft:
    """parse_journal_pool 的产物、sync_journal_rules 的输入。"""

    code: str          # 纯 6 位数字，无交易所前缀，与 journal/前端一致
    name: str
    line: str          # s1 | s2 | ma5 | buy_zone
    direction: str     # break_below | touch | cross_above
    price_level: float
    confirm: str       # tick | minute
    note: str = ""
    notify: bool = True
    confirm_bars: int = 1


@dataclass(frozen=True)
class JournalMember:
    """One valid code/name row from a closing journal, including invalid levels."""

    code: str
    name: str
    levels: dict[str, float] = field(default_factory=dict)
    gap_pct: float | None = None
    drafts: tuple[RuleDraft, ...] = ()
    invalid_reason: str = ""
    journal_date: str = ""


def init_db() -> None:
    with db.get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS alert_rules (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL DEFAULT 1,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              source TEXT NOT NULL,          -- 'journal' | 'holding' | 'manual'
              line TEXT NOT NULL,            -- 's1'|'s2'|'ma5'|'buy_zone'|'custom'
              direction TEXT NOT NULL,       -- 'break_below'|'touch'|'cross_above'
              price_level REAL NOT NULL,
              tolerance REAL NOT NULL DEFAULT 0.0025,
              confirm TEXT NOT NULL,         -- 'tick'|'minute'
              auto_level INTEGER NOT NULL DEFAULT 0,  -- 1=线位每日 08:55 按最新日K重算（M5）
              recurring INTEGER NOT NULL DEFAULT 1,   -- 1=跨日重挂（V2 有效期）；0=仅当日
              trade_date TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'armed',
              fired_at TEXT, fired_price REAL,
              note TEXT, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_alert_rules_date ON alert_rules(trade_date, status);

            CREATE TABLE IF NOT EXISTS alert_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              rule_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL DEFAULT 1,
              code TEXT NOT NULL, name TEXT NOT NULL,
              trade_date TEXT NOT NULL,
              line TEXT NOT NULL, direction TEXT NOT NULL,
              price_level REAL NOT NULL, fired_price REAL, fired_at TEXT NOT NULL,
              context_json TEXT,
              channel TEXT DEFAULT 'bark', delivered INTEGER DEFAULT 0,
              confirmed INTEGER DEFAULT 1
            );
            CREATE INDEX IF NOT EXISTS idx_alert_events_date ON alert_events(trade_date, code);

            CREATE TABLE IF NOT EXISTS alert_auction_digests (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              slot TEXT NOT NULL,
              title TEXT NOT NULL,
              body TEXT NOT NULL,
              delivered INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              delivered_at TEXT,
              UNIQUE(user_id, trade_date, slot)
            );

            CREATE TABLE IF NOT EXISTS alert_plan_sources (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              source TEXT NOT NULL,          -- 'journal' | 'holding'
              gap_pct REAL,
              levels_json TEXT,
              invalid_reason TEXT,
              journal_date TEXT,
              created_at TEXT NOT NULL,
              UNIQUE(user_id, trade_date, code, source)
            );
            CREATE INDEX IF NOT EXISTS idx_alert_plan_sources_date
              ON alert_plan_sources(user_id, trade_date);

            CREATE TABLE IF NOT EXISTS alert_sync_runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              source TEXT NOT NULL,
              status TEXT NOT NULL,
              details_json TEXT,
              created_at TEXT NOT NULL,
              UNIQUE(user_id, trade_date, source)
            );

            CREATE TABLE IF NOT EXISTS alert_manual_members (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              code TEXT NOT NULL,
              name TEXT NOT NULL,
              created_at TEXT NOT NULL,
              removed_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_alert_manual_member_active
              ON alert_manual_members(user_id, code) WHERE removed_at IS NULL;

            CREATE TABLE IF NOT EXISTS alert_action_acks (
              event_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              acknowledged_at TEXT NOT NULL,
              reason TEXT NOT NULL DEFAULT 'user',
              PRIMARY KEY(event_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS alert_plan_mutes (
              user_id INTEGER NOT NULL,
              trade_date TEXT NOT NULL,
              code TEXT NOT NULL,
              created_at TEXT NOT NULL,
              PRIMARY KEY(user_id, trade_date, code)
            );

            CREATE TABLE IF NOT EXISTS alert_plan_rule_mutes (
              user_id INTEGER NOT NULL,
              code TEXT NOT NULL,
              line TEXT NOT NULL,
              direction TEXT NOT NULL,
              created_at TEXT NOT NULL,
              PRIMARY KEY(user_id, code, line, direction)
            );
            """
        )
        # M5/V2 迁移：存量库补列。幂等：PRAGMA 探测为主 + 兜底捕获
        # duplicate column（对照 portfolio.py 的 ALTER 惯例，生产库平滑升级，
        # 重复 init_db 不炸）。
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(alert_rules)").fetchall()}
        for col, ddl in (
            ("auto_level", "ALTER TABLE alert_rules"
             " ADD COLUMN auto_level INTEGER NOT NULL DEFAULT 0"),
            ("recurring", "ALTER TABLE alert_rules"
             " ADD COLUMN recurring INTEGER NOT NULL DEFAULT 1"),
            ("notify", "ALTER TABLE alert_rules"
             " ADD COLUMN notify INTEGER NOT NULL DEFAULT 1"),
            ("confirm_bars", "ALTER TABLE alert_rules"
             " ADD COLUMN confirm_bars INTEGER NOT NULL DEFAULT 1"),
            ("watching_at", "ALTER TABLE alert_rules ADD COLUMN watching_at TEXT"),
            ("confirmed_bars", "ALTER TABLE alert_rules"
             " ADD COLUMN confirmed_bars INTEGER NOT NULL DEFAULT 0"),
            ("plan_managed", "ALTER TABLE alert_rules"
             " ADD COLUMN plan_managed INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in cols:
                try:
                    conn.execute(ddl)
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
        # Existing automatic rules gain the new notification/confirmation semantics.
        # The predicate is scoped to automatic sources so repeated startup never
        # rewrites manual-rule choices. Journal S2 is rebuilt with notify=1 by
        # sync_journal_rules; only MA5 / buy-zone upper edge stay silent here.
        conn.execute(
            """UPDATE alert_rules SET notify=0
               WHERE source='journal'
                 AND (line='ma5'
                      OR (line='buy_zone' AND direction='cross_above'))"""
        )
        conn.execute(
            """UPDATE alert_rules SET notify=1
               WHERE line='s2' AND direction='break_below'
                 AND (source='journal'
                      OR (source='manual' AND plan_managed=1))"""
        )
        conn.execute(
            """UPDATE alert_rules SET confirm_bars=2
               WHERE source IN ('journal','holding')
                 AND (line='s1'
                      OR (line='buy_zone' AND direction='touch'))"""
        )


def _as_float(value) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_gap_up(value) -> float | None:
    """`高开不追阈值` 是 "4%" 这类字符串，去百分号 → 4.0；解析不了返回 None。"""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().rstrip("%").strip()
    return _as_float(value)


def _buy_zone_bounds(raw) -> tuple[float, float] | None:
    """Parse both ``lo至hi`` and the single-price/journal-note variants."""
    if raw is None:
        return None
    text = str(raw).strip()
    match = re.match(
        r"^\s*(\d+(?:\.\d+)?)\s*(?:至\s*(\d+(?:\.\d+)?))?", text)
    if not match:
        return None
    if "至" in text and match.group(2) is None:
        return None
    lo = _as_float(match.group(1))
    hi = _as_float(match.group(2)) if match.group(2) is not None else lo
    if lo is None or hi is None or lo <= 0 or hi <= 0:
        return None
    if lo > hi:
        lo, hi = hi, lo
    return lo, hi


def _zone_lower_notifies(s1: float | None, buy_lo: float) -> bool:
    """买入区间下沿是否单独提醒：没有 S1，或下沿与 S1 的容差带不重叠。

    重合或相邻时只由 S1 提醒，同一价位不响两次；下沿低于 S1（持仓建议线位
    退化、上下沿被交换后可能出现）同样交给 S1。
    """
    if s1 is None:
        return True
    return buy_lo * (1 - DEFAULT_TOLERANCE) > s1 * (1 + DEFAULT_TOLERANCE)


def _same_price(left: float | None, right: float | None,
                tol: float = DEFAULT_TOLERANCE) -> bool:
    if left is None or right is None:
        return False
    return abs(left - right) <= max(left * tol, 0.011)


def _level_above(level: float | None, risk: float | None,
                 tol: float = DEFAULT_TOLERANCE) -> bool:
    """价位是否明确站在风险线上方（留出容差，贴着线不算）。"""
    if level is None:
        return False
    if risk is None:
        return True
    return level * (1 - tol) > risk * (1 + tol)


def _buy_line_allowed(levels: dict,
                      tol: float = DEFAULT_TOLERANCE) -> dict[str, bool]:
    """哪些买点线真正可执行：风险线之上、且不是深水回踩。

    风险线优先：S2 或买入下沿已经贴着/低于 S2 时，不再把同一价位说成买点。
    区间下沿明显高于 S1 时（通常是 MA5 高于 S1），第一买点应是下沿，S1 只是
    最低容忍位，不再单独提醒。
    """
    s1 = _as_float(levels.get("s1"))
    s2 = _as_float(levels.get("s2"))
    buy_lo = _as_float(levels.get("buy_lo"))
    buy_hi = _as_float(levels.get("buy_hi"))
    if buy_lo is not None and buy_hi is not None and buy_lo > buy_hi:
        buy_lo, buy_hi = buy_hi, buy_lo
    s1_deep = (
        s1 is not None and buy_lo is not None
        and buy_lo * (1 - tol) > s1 * (1 + tol)
    )
    return {
        "s1": _level_above(s1, s2, tol) and not s1_deep,
        "buy_zone": bool(
            buy_lo is not None
            and _level_above(buy_lo, s2, tol)
            and _zone_lower_notifies(s1, buy_lo)
        ),
        "s1_deep": s1_deep,
    }


def _buy_zone_drafts(
    code: str,
    name: str,
    raw,
    gap_note: str,
    where: str,
    *,
    notify_lower: bool,
) -> list[RuleDraft]:
    """Split a buy zone into lower touch / upper cross_above rules."""
    bounds = _buy_zone_bounds(raw)
    if bounds is None:
        logger.warning("%s 买入区间=%r 解析失败，跳过该线", where, raw)
        return []
    lo, hi = bounds
    drafts = []
    for edge, level, direction in (("下沿", lo, "touch"), ("上沿", hi, "cross_above")):
        note = "｜".join(s for s in (f"买入区间{edge}", gap_note) if s)
        drafts.append(RuleDraft(
            code, name, "buy_zone", direction, level, "minute", note,
            notify=(notify_lower if direction == "touch" else False),
            confirm_bars=2 if direction == "touch" else 1,
        ))
    return drafts


def _member_from_item(item, idx: int, source: str) -> JournalMember | None:
    """One journal row -> a plan member plus parseable rule drafts."""
    where = f"{source} 观察池#{idx}"
    if not isinstance(item, dict):
        logger.warning("%s 不是对象，跳过：%r", where, item)
        return None
    code = astock.normalize_code(item.get("code") or "")
    name = str(item.get("name") or "").strip()
    if len(code) != 6 or not name:
        logger.warning("%s code/name 非法（code=%r name=%r），跳过",
                       where, item.get("code"), item.get("name"))
        return None
    support = item.get("支撑位")
    levels: dict[str, float] = {}
    if not isinstance(support, dict):
        logger.warning("%s（%s %s）缺少支撑位，保留为待确认成员", where, code, name)
        return JournalMember(code=code, name=name)
    gap = _parse_gap_up(item.get("高开不追阈值"))
    gap_note = f"高开不追{gap:g}%" if gap is not None else ""
    for key, (direction, confirm) in _LINE_DEFAULTS.items():
        level = _as_float(support.get(key))
        if level is None or level <= 0:
            if support.get(key) is not None:
                logger.warning("%s（%s %s）%s=%r 非数值，跳过该线",
                               where, code, name, key, support.get(key))
            continue
        levels[key] = level
    zone = _buy_zone_bounds(support.get("买入区间"))
    if zone is not None:
        levels["buy_lo"], levels["buy_hi"] = zone
    allowed = _buy_line_allowed(levels)
    drafts: list[RuleDraft] = []
    for key, (direction, confirm) in _LINE_DEFAULTS.items():
        level = levels.get(key)
        if level is None:
            continue
        drafts.append(RuleDraft(
            code, name, key, direction, level, confirm, gap_note,
            # 观察池的 S2 是“今天别碰”的失效线，必须推送；S1 只在不是
            # 深水线、且没和 S2 重合时才作为买点提醒。
            notify=allowed["s1"] if key == "s1" else key == "s2",
            confirm_bars=2 if key == "s1" else 1,
        ))
    drafts.extend(_buy_zone_drafts(
        code, name, support.get("买入区间"), gap_note, where,
        notify_lower=allowed["buy_zone"],
    ))
    if not drafts:
        logger.warning("%s（%s %s）无任何可用线位，保留为待确认成员",
                       where, code, name)
    return JournalMember(
        code=code,
        name=name,
        levels=levels,
        gap_pct=gap,
        drafts=tuple(drafts),
    )


def _drafts_from_item(item, idx: int, source: str) -> list[RuleDraft]:
    member = _member_from_item(item, idx, source)
    return list(member.drafts) if member is not None else []


def parse_journal_members(path) -> list[JournalMember]:
    """Parse every valid code/name member, even when its levels are unusable."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("journal 读取/解析失败 %s: %s", path, exc)
        return []
    pool = data.get("观察池") if isinstance(data, dict) else None
    if not isinstance(pool, list) or not pool:
        logger.warning("journal %s 观察池缺失或为空", path.name)
        return []
    match = _JOURNAL_RE.match(path.name)
    journal_date = match.group(1) if match else ""
    members: list[JournalMember] = []
    for idx, item in enumerate(pool):
        member = _member_from_item(item, idx, path.name)
        if member is not None:
            members.append(JournalMember(
                code=member.code,
                name=member.name,
                levels=member.levels,
                gap_pct=member.gap_pct,
                drafts=member.drafts,
                invalid_reason=member.invalid_reason,
                journal_date=journal_date,
            ))
    return members


def parse_journal_pool(path) -> list[RuleDraft]:
    """解析 journal 观察池 → 规则草稿列表。观察池空/文件坏返回 []。"""
    drafts: list[RuleDraft] = []
    for member in parse_journal_members(path):
        drafts.extend(member.drafts)
    return drafts


def _latest_journal_path(root: Path, before: str | None = None) -> Path | None:
    """journal 目录下最新一份收盘 journal（{date}.json，可带 -HHMM 重生成后缀，
    同日取后缀更大者）。``before`` 用于强制只取严格早于交易日的日报，
    目录缺失/为空返回 None。"""
    if before is not None:
        date.fromisoformat(before)
    try:
        entries = list(root.iterdir())
    except OSError:
        return None
    best: Path | None = None
    best_key: tuple[str, str] = ("", "")
    for entry in entries:
        m = _JOURNAL_RE.match(entry.name)
        if not m or not entry.is_file():
            continue
        if before is not None and m.group(1) >= before:
            continue
        key = (m.group(1), m.group(2) or "")  # ISO 日期与 HHMM 均可直接字符串比较
        if key > best_key:
            best, best_key = entry, key
    return best


def _target_user_ids(user_id: int | None) -> list[int]:
    """Resolve user for background sync; bound strictly to the single Bark owner."""
    if user_id is not None:
        return [int(user_id)]
    owner_id = bark.get_owner_user_id()
    return [owner_id] if owner_id is not None else [1]


@ttl_cache(TTL_SLOW)
def _journal_kline(code: str) -> dict:
    """Unadjusted daily K used to validate report levels against T-day OHLC."""
    return astock.tencent_kline_with_ma(code, limit=20, adjust="")


def _journal_bar(code: str, journal_date: str, daily_bar_fn=None) -> dict:
    """Return one validated daily bar as ``{open, low, close}`` or ``{}``."""
    fetch = daily_bar_fn or _journal_kline
    try:
        data = fetch(code)
    except Exception:
        logger.warning("日报支撑位校验：%s 日K拉取异常", code, exc_info=True)
        return {}
    if not isinstance(data, dict):
        return {}
    if _as_float(data.get("open")) and _as_float(data.get("low")):
        return {
            "open": _as_float(data.get("open")),
            "low": _as_float(data.get("low")),
            "close": _as_float(data.get("close")),
        }
    for row in data.get("rows") or []:
        if not isinstance(row, dict):
            continue
        if str(row.get("time") or "")[:10] != journal_date:
            continue
        open_ = _as_float(row.get("open"))
        low_ = _as_float(row.get("low"))
        if open_ and low_:
            return {"open": open_, "low": low_, "close": _as_float(row.get("close"))}
    return {}


def _validate_journal_member(member: JournalMember, daily_bar_fn=None) -> JournalMember:
    """Reject report levels that disagree with T-day unadjusted open/low."""
    if not member.journal_date:
        reason = "journal_date_missing"
    else:
        bar = _journal_bar(member.code, member.journal_date, daily_bar_fn)
        reason = ""
        if not bar:
            reason = "daily_bar_unavailable"
        else:
            s1 = _as_float(member.levels.get("s1"))
            s2 = _as_float(member.levels.get("s2"))
            buy_lo = _as_float(member.levels.get("buy_lo"))
            buy_hi = _as_float(member.levels.get("buy_hi"))
            problems: list[str] = []
            if s1 is None:
                problems.append("s1_missing")
            elif abs(s1 / bar["open"] - 1) > 0.003:
                problems.append(
                    f"s1_open_mismatch(report={s1:g},open={bar['open']:g})")
            if s2 is None:
                problems.append("s2_missing")
            elif abs(s2 / bar["low"] - 1) > 0.003:
                problems.append(
                    f"s2_low_mismatch(report={s2:g},low={bar['low']:g})")
            if buy_lo is None or buy_hi is None:
                problems.append("buy_zone_missing")
            elif buy_lo > buy_hi:
                problems.append("buy_zone_inverted")
            elif s2 is not None and buy_lo < s2 * (1 - 0.003):
                problems.append(
                    f"buy_zone_below_s2(lo={buy_lo:g},s2={s2:g})")
            reason = ",".join(problems)
    if not reason:
        return member
    return JournalMember(
        code=member.code,
        name=member.name,
        levels=member.levels,
        gap_pct=member.gap_pct,
        drafts=(),
        invalid_reason=reason,
        journal_date=member.journal_date,
    )


def _record_sync_run(conn: sqlite3.Connection, user_id: int, trade_date: str,
                     source: str, status: str, details: dict) -> None:
    conn.execute(
        """INSERT INTO alert_sync_runs (
               user_id, trade_date, source, status, details_json, created_at)
           VALUES (?,?,?,?,?,datetime('now'))
           ON CONFLICT(user_id, trade_date, source) DO UPDATE SET
               status=excluded.status,
               details_json=excluded.details_json,
               created_at=excluded.created_at""",
        (user_id, trade_date, source, status,
         json.dumps(details, ensure_ascii=False)),
    )


def sync_journal_rules(trade_date: str, *, journal_dir=None, user_id: int | None = None,
                       daily_bar_fn=None) -> dict:
    """Read the latest strictly-earlier journal and rebuild today's watch plan.

    - delete+insert 同一连接事务，只动 journal 来源，manual 规则不受影响；
    - journal 缺失或观察池不可用 → 不写库、不沿用旧线位（S1/S2 是 T 日水位
      对 T+1 的语义，隔日必失效），记 WARNING 并返回明确结果，仅手动规则生效。
    - every valid code/name remains a plan member; invalid levels become
      ``数据待确认`` and never create triggerable rules.
    """
    date.fromisoformat(trade_date)
    root = Path(journal_dir) if journal_dir else (REPORTS_DIR / "journal")
    latest = _latest_journal_path(root, before=trade_date)
    if latest is None:
        logger.warning("盯盘同步：%s 无收盘 journal，%s 不沿用旧线位，仅手动规则生效",
                       root, trade_date)
        return {"ok": False, "reason": "journal_missing", "trade_date": trade_date,
                "journal": None, "inserted": 0}
    raw_members = parse_journal_members(latest)
    if not raw_members:
        logger.warning("盯盘同步：%s 观察池为空或全部脏数据，%s 不沿用旧线位，仅手动规则生效",
                       latest.name, trade_date)
        init_db()
        for uid in _target_user_ids(user_id):
            with db.get_conn() as conn:
                conn.execute(
                    "DELETE FROM alert_rules"
                    " WHERE trade_date=? AND source='journal' AND user_id=?",
                    (trade_date, uid))
                conn.execute(
                    "DELETE FROM alert_plan_sources"
                    " WHERE trade_date=? AND source='journal' AND user_id=?",
                    (trade_date, uid))
                _record_sync_run(conn, uid, trade_date, "journal", "pool_empty", {})
        return {"ok": False, "reason": "pool_empty", "trade_date": trade_date,
                "journal": latest.name, "inserted": 0}
    members = [_validate_journal_member(member, daily_bar_fn) for member in raw_members]
    invalid = [m for m in members if m.invalid_reason]
    drafts = [
        (member, draft)
        for member in members
        if not member.invalid_reason
        for draft in member.drafts
    ]
    init_db()
    inserted_rules = 0
    uids = _target_user_ids(user_id)
    for uid in uids:
        with db.get_conn() as conn:
            conn.execute(
                "DELETE FROM alert_rules"
                " WHERE trade_date=? AND source='journal' AND user_id=?",
                (trade_date, uid))
            conn.execute(
                "DELETE FROM alert_plan_sources"
                " WHERE trade_date=? AND source='journal' AND user_id=?",
                (trade_date, uid))
            conn.executemany(
                """INSERT INTO alert_plan_sources (
                       user_id, trade_date, code, name, source, gap_pct,
                       levels_json, invalid_reason, journal_date, created_at)
                   VALUES (?,?,?,?,'journal',?,?,?,?,datetime('now'))""",
                [(uid, trade_date, m.code, m.name, m.gap_pct,
                  json.dumps(m.levels, ensure_ascii=False),
                  m.invalid_reason or None, m.journal_date)
                 for m in members],
            )
            conn.executemany(
                """INSERT INTO alert_rules (
                       user_id, code, name, source, line, direction, price_level,
                       confirm, notify, confirm_bars, trade_date, note, created_at)
                   VALUES (?,?,?,'journal',?,?,?,?,?,?,?,?,datetime('now'))""",
                [(uid, d.code, d.name, d.line, d.direction, d.price_level,
                  d.confirm, 1 if d.notify else 0, d.confirm_bars,
                  trade_date, d.note) for _, d in drafts],
            )
            _record_sync_run(conn, uid, trade_date, "journal", "synced", {
                "journal": latest.name,
                "members": len(members),
                "rules": len(drafts),
                "invalid": len(invalid),
            })
        inserted_rules += len(drafts)
    logger.info(
        "盯盘同步：%s 依据 %s 重建 %d 只成员、%d 条 journal 规则（待确认 %d 只）",
        trade_date, latest.name, len(members), inserted_rules, len(invalid))
    return {"ok": True, "reason": "synced", "trade_date": trade_date,
            "journal": latest.name, "inserted": inserted_rules,
            "members": len(members), "invalid": len(invalid),
            "invalid_stocks": [
                {"code": m.code, "name": m.name, "reason": m.invalid_reason}
                for m in invalid
            ]}


def _holding_rows(user_id: int | None = None) -> list[dict]:
    """当前仍有份额的持仓；旧库尚未迁移 user_id 时返回空，不阻断手动规则。"""
    portfolio.init_db()
    sql = (
        "SELECT user_id, code, name, cost, shares FROM holdings "
        "WHERE shares > 0 AND user_id IS NOT NULL"
    )
    params: list = []
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    sql += " ORDER BY user_id, id"
    try:
        with db.get_conn() as conn:
            rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        # holdings 表存在但还没有 user_id（首次启动迁移前）：不制造错误规则。
        return []
    return [dict(r) for r in rows]


def _holding_drafts(code: str, name: str, result: dict) -> list[RuleDraft]:
    """把建议线位转换为持仓每日自动规则。"""
    note = "持仓自动同步"
    zone = result.get("buy_zone")
    lo = hi = None
    if isinstance(zone, (list, tuple)) and len(zone) == 2:
        lo, hi = _as_float(zone[0]), _as_float(zone[1])
        if not (lo and hi and lo > 0 and hi > 0):
            lo = hi = None
        elif lo > hi:
            lo, hi = hi, lo
    line_levels = {
        key: result[key] for key in ("s1", "s2", "ma5") if result.get(key) is not None
    }
    if lo is not None and hi is not None:
        line_levels.update(buy_lo=lo, buy_hi=hi)
    allowed = _buy_line_allowed(line_levels)
    s2 = _as_float(result.get("s2"))
    ma5 = _as_float(result.get("ma5"))
    ma5_earlier = (
        ma5 is not None and s2 is not None
        and ma5 > s2 * (1 + DEFAULT_TOLERANCE)
    )
    drafts: list[RuleDraft] = []
    for line, (direction, confirm) in _LINE_DEFAULTS.items():
        level = _as_float(result.get(line))
        if level is None or level <= 0:
            continue
        if line == "s1":
            notify = allowed["s1"]
        elif line == "ma5":
            # MA5 只有在 S2 上方才是更早的减仓提醒；低于/贴着最后一道线
            # 时不重复喊“先减”，否则会出现先卖出再减仓的倒序。
            notify = ma5_earlier
        else:
            notify = True
        drafts.append(RuleDraft(
            code, name, line, direction, level, confirm, note,
            # 持仓的 S1 只有在 S2 上方、且不是深水线时才作为加仓提醒。
            notify=notify,
            confirm_bars=2 if line == "s1" else 1,
        ))
    if lo is not None and hi is not None:
        drafts.append(RuleDraft(
            code, name, "buy_zone", "touch", lo, "minute",
            "买入区间下沿｜持仓自动同步",
            notify=allowed["buy_zone"],
            confirm_bars=2))
        drafts.append(RuleDraft(
            code, name, "buy_zone", "cross_above", hi, "minute",
            "买入区间上沿｜持仓自动同步",
            notify=False, confirm_bars=1))
    return drafts


def _manual_plan_drafts(code: str, name: str, levels: dict) -> list[RuleDraft]:
    """Build observation-only rules for a manually added plan member."""
    drafts: list[RuleDraft] = []
    note = "手动股票自动观察"
    allowed = _buy_line_allowed(levels)
    for line, (direction, confirm) in _LINE_DEFAULTS.items():
        level = _as_float(levels.get(line))
        if level is None or level <= 0:
            continue
        drafts.append(RuleDraft(
            code, name, line, direction, level, confirm, note,
            notify=allowed["s1"] if line == "s1" else line == "s2",
            confirm_bars=2 if line == "s1" else 1,
        ))
    lo = _as_float(levels.get("buy_lo"))
    hi = _as_float(levels.get("buy_hi"))
    if lo and hi and lo > 0 and hi > 0:
        if lo > hi:
            lo, hi = hi, lo
        drafts.append(RuleDraft(
            code, name, "buy_zone", "touch", lo, "minute", note,
            notify=allowed["buy_zone"],
            confirm_bars=2))
        drafts.append(RuleDraft(
            code, name, "buy_zone", "cross_above", hi, "minute", note,
            notify=False, confirm_bars=1))
    return drafts


def sync_holding_rules(trade_date: str, *, user_id: int | None = None,
                       kline_fn=None, now: datetime | None = None) -> dict:
    """把当前持仓按用户对账进当日盯盘规则。

    - 每日首轮与 journal 同步后调用；幂等，盘中进程重启也不会重置已触发状态；
    - 同一股票同时来自 journal 时仍生成 holding 规则，持仓身份由
      get_active_rules/build_stock_plans 优先；
    - 同一股票已有 manual 规则的同线型/方向时不重复；
    - 新建 holding 买点若与 journal 同价且已 fired/watching，复制状态，
      避免当日买入后把第一批买点再次推送成加仓点；
    - 移除持仓或日K失败后重试成功时，相关 holding 规则会被清理；
      单只股票拉取失败时保留它已有的 holding 规则，避免网络抖动误删；
    - 已触发/分钟观察中的规则不覆盖 price_level/status，只同步展示名称。
    """
    date.fromisoformat(trade_date)
    if user_id is None:
        user_id = bark.get_owner_user_id()
    holdings = _holding_rows(user_id)
    query_uid = user_id

    grouped: dict[tuple[int, str], str] = {}
    for row in holdings:
        code = astock.normalize_code(row.get("code") or "")
        uid = int(row.get("user_id") or 0)
        if uid <= 0 or len(code) != 6:
            logger.warning("盯盘持仓同步：忽略非法持仓 user=%r code=%r",
                           row.get("user_id"), row.get("code"))
            continue
        key = (uid, code)
        name = str(row.get("name") or "").strip()
        grouped[key] = grouped.get(key) or name or code

    init_db()
    existing_rows: list[dict] = []
    journal_states: dict[tuple[int, str, str, str], dict] = {}
    manual_keys: set[tuple[int, str, str, str]] = set()
    with db.get_conn() as conn:
        sql = (
            "SELECT user_id, code, line, direction, source, status, name, "
            "price_level, tolerance, confirm, notify, confirm_bars, watching_at, "
            "confirmed_bars, fired_at, fired_price, note, id, plan_managed "
            "FROM alert_rules WHERE trade_date=?"
        )
        params: list = [trade_date]
        if query_uid is not None:
            sql += " AND user_id=?"
            params.append(query_uid)
        rows = conn.execute(sql, params).fetchall()
    for row in rows:
        item = dict(row)
        key = (int(item["user_id"]), item["code"])
        if item["source"] == "journal" or (
                item["source"] == "manual" and int(item.get("plan_managed") or 0) == 1):
            journal_states[
                (int(item["user_id"]), item["code"], item["line"], item["direction"])
            ] = item
        elif item["source"] == "holding":
            existing_rows.append(item)
        elif item["source"] == "manual" and int(item.get("plan_managed") or 0) == 0:
            manual_keys.add(key + (item["line"], item["direction"]))

    desired: dict[tuple[int, str, str, str], RuleDraft] = {}
    protected_codes: set[tuple[int, str]] = set()
    source_levels: dict[tuple[int, str], dict] = {}
    skipped = failed = 0
    for (uid, code), name in sorted(grouped.items()):
        result = suggest_levels(code, kline_fn=kline_fn, now=now)
        if not result.get("ok"):
            failed += 1
            protected_codes.add((uid, code))
            logger.warning("盯盘持仓同步：%s %s 无建议线位（%s），保留已有规则",
                           uid, code, result.get("reason"))
            continue
        zone = result.get("buy_zone")
        source_levels[(uid, code)] = {
            key: result[key] for key in ("s1", "s2", "ma5")
            if _as_float(result.get(key)) is not None
        }
        if isinstance(zone, (list, tuple)) and len(zone) == 2:
            source_levels[(uid, code)]["buy_lo"] = _as_float(zone[0])
            source_levels[(uid, code)]["buy_hi"] = _as_float(zone[1])
        for draft in _holding_drafts(code, name, result):
            key = (uid, code, draft.line, draft.direction)
            if key in manual_keys:
                skipped += 1
                continue
            desired[key] = draft

    existing: dict[tuple[int, str, str, str], dict] = {
        (int(r["user_id"]), r["code"], r["line"], r["direction"]): r
        for r in existing_rows
    }
    inserted = updated = deleted = 0
    with db.get_conn() as conn:
        if query_uid is None:
            source_rows = conn.execute(
                "SELECT user_id, code, levels_json FROM alert_plan_sources"
                " WHERE trade_date=? AND source='holding'", (trade_date,)).fetchall()
        else:
            source_rows = conn.execute(
                "SELECT user_id, code, levels_json FROM alert_plan_sources"
                " WHERE trade_date=? AND source='holding' AND user_id=?",
                (trade_date, query_uid)).fetchall()
        previous_levels = {
            (int(r["user_id"]), r["code"]): r["levels_json"] for r in source_rows
        }

        for (uid, code), name in sorted(grouped.items()):
            levels = source_levels.get((uid, code))
            levels_json = (
                json.dumps(levels, ensure_ascii=False)
                if levels is not None else previous_levels.get((uid, code))
            )
            if (uid, code) in protected_codes and levels_json is None:
                levels_json = json.dumps({}, ensure_ascii=False)
            conn.execute(
                """INSERT INTO alert_plan_sources (
                       user_id, trade_date, code, name, source, levels_json,
                       invalid_reason, created_at)
                   VALUES (?,?,?,?,'holding',?,?,datetime('now'))
                   ON CONFLICT(user_id, trade_date, code, source) DO UPDATE SET
                       name=excluded.name,
                       levels_json=COALESCE(excluded.levels_json, levels_json),
                       invalid_reason=excluded.invalid_reason""",
                (uid, trade_date, code, name, levels_json,
                 "kline_unavailable" if (uid, code) in protected_codes else None),
            )

        if query_uid is None:
            stale_sources = conn.execute(
                "SELECT id, user_id, code FROM alert_plan_sources"
                " WHERE trade_date=? AND source='holding'", (trade_date,)).fetchall()
        else:
            stale_sources = conn.execute(
                "SELECT id, user_id, code FROM alert_plan_sources"
                " WHERE trade_date=? AND source='holding' AND user_id=?",
                (trade_date, query_uid)).fetchall()
        for row in stale_sources:
            if (int(row["user_id"]), row["code"]) not in grouped:
                conn.execute("DELETE FROM alert_plan_sources WHERE id=?", (row["id"],))

        for (uid, code, line, direction), draft in desired.items():
            old = existing.get((uid, code, line, direction))
            if old is None:
                inherited = journal_states.get((uid, code, line, direction))
                inherit_state = (
                    inherited is not None
                    and abs(float(inherited["price_level"]) - draft.price_level) < 1e-9
                    and inherited["status"] in ("fired", "watching")
                )
                status = inherited["status"] if inherit_state else "armed"
                fired_at = inherited.get("fired_at") if inherit_state else None
                fired_price = inherited.get("fired_price") if inherit_state else None
                watching_at = inherited.get("watching_at") if inherit_state else None
                confirmed_bars = (
                    int(inherited.get("confirmed_bars") or 0) if inherit_state else 0)
                conn.execute(
                    """INSERT INTO alert_rules (
                           user_id, code, name, source, line, direction, price_level,
                           tolerance, confirm, notify, confirm_bars, watching_at,
                           confirmed_bars, auto_level, recurring, trade_date,
                           status, fired_at, fired_price, note, created_at)
                       VALUES (?,?,?,'holding',?,?,?,?,?,?,?,?,?,0,1,?,?,?,?,?,datetime('now'))""",
                    (uid, code, draft.name, line, direction, draft.price_level,
                     DEFAULT_TOLERANCE, draft.confirm, 1 if draft.notify else 0,
                     draft.confirm_bars, watching_at, confirmed_bars, trade_date,
                     status, fired_at, fired_price, draft.note))
                inserted += 1
                continue
            if old["status"] in ("fired", "watching"):
                conn.execute(
                    "UPDATE alert_rules SET name=?, notify=?, confirm_bars=? WHERE id=?",
                    (draft.name, 1 if draft.notify else 0, draft.confirm_bars,
                     old["id"]))
                continue
            if old["status"] == "paused":
                conn.execute(
                    """UPDATE alert_rules
                       SET name=?, price_level=?, tolerance=?, confirm=?, notify=?,
                           confirm_bars=?, watching_at=NULL, confirmed_bars=0, note=?,
                           auto_level=0, recurring=1
                       WHERE id=?""",
                    (draft.name, draft.price_level, DEFAULT_TOLERANCE, draft.confirm,
                     1 if draft.notify else 0, draft.confirm_bars, draft.note,
                     old["id"]))
                updated += 1
                continue
            conn.execute(
                """UPDATE alert_rules
                   SET name=?, price_level=?, tolerance=?, confirm=?, notify=?,
                       confirm_bars=?, watching_at=NULL, confirmed_bars=0, note=?,
                       auto_level=0, recurring=1, status='armed'
                   WHERE id=?""",
                (draft.name, draft.price_level, DEFAULT_TOLERANCE, draft.confirm,
                 1 if draft.notify else 0, draft.confirm_bars, draft.note,
                 old["id"]))
            updated += 1

        for key, old in existing.items():
            uid, code, _, _ = key
            if key in desired:
                continue
            if (uid, code) in protected_codes:
                continue
            conn.execute("DELETE FROM alert_rules WHERE id=?", (old["id"],))
            deleted += 1

    result = {
        "ok": True,
        "trade_date": trade_date,
        "holdings": len(grouped),
        "inserted": inserted,
        "updated": updated,
        "deleted": deleted,
        "skipped": skipped,
        "failed": failed,
    }
    if any(result[k] for k in ("inserted", "updated", "deleted", "failed")):
        logger.info("盯盘持仓同步：%s", result)
    return result


_RULE_COLUMNS = (
    "id, user_id, code, name, source, line, direction, price_level, tolerance, "
    "confirm, notify, confirm_bars, watching_at, confirmed_bars, auto_level, "
    "recurring, plan_managed, trade_date, status, fired_at, fired_price, note, created_at"
)


def get_rules(trade_date: str, user_id: int | None = None) -> list[dict]:
    """按日期查规则（可选按 user_id 过滤），按 股票→线型 排序。"""
    date.fromisoformat(trade_date)
    init_db()
    sql = f"SELECT {_RULE_COLUMNS} FROM alert_rules WHERE trade_date=?"
    params: list = [trade_date]
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    sql += (" ORDER BY code, CASE line WHEN 's1' THEN 1 WHEN 's2' THEN 2"
            " WHEN 'ma5' THEN 3 WHEN 'buy_zone' THEN 4 ELSE 5 END, price_level")
    with db.get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_plan_sources(trade_date: str, user_id: int) -> list[dict]:
    """Today's journal/holding members, independent of rule lifecycle."""
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT id, user_id, trade_date, code, name, source, gap_pct,
                      levels_json, invalid_reason, journal_date, created_at
               FROM alert_plan_sources
               WHERE user_id=? AND trade_date=?
               ORDER BY code, CASE source WHEN 'holding' THEN 0 ELSE 1 END""",
            (user_id, trade_date)).fetchall()
    out: list[dict] = []
    for row in rows:
        item = dict(row)
        try:
            levels = json.loads(item.get("levels_json") or "{}")
        except ValueError:
            levels = {}
        item["levels"] = levels if isinstance(levels, dict) else {}
        out.append(item)
    return out


def get_plan_user_ids(trade_date: str) -> list[int]:
    """Users with a stock plan today, including journal syncs with no rules."""
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT user_id FROM alert_plan_sources WHERE trade_date=?
               UNION
               SELECT user_id FROM alert_rules
                 WHERE trade_date=? AND (source IN ('journal','holding')
                   OR (source='manual' AND plan_managed=1))""",
            (trade_date, trade_date)).fetchall()
    return sorted({int(r["user_id"]) for r in rows})


def get_plan_codes(trade_date: str, user_id: int | None = None) -> list[str]:
    """All stock codes needed for plans, optionally scoped to one user."""
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        if user_id is None:
            rows = conn.execute(
                """SELECT code FROM alert_plan_sources WHERE trade_date=?
                   UNION
                   SELECT code FROM alert_rules
                     WHERE trade_date=? AND (source IN ('journal','holding')
                       OR (source='manual' AND plan_managed=1))""",
                (trade_date, trade_date)).fetchall()
        else:
            rows = conn.execute(
                """SELECT code FROM alert_plan_sources
                     WHERE trade_date=? AND user_id=?
                   UNION
                   SELECT code FROM alert_rules
                     WHERE trade_date=? AND user_id=?
                       AND (source IN ('journal','holding')
                         OR (source='manual' AND plan_managed=1))""",
                (trade_date, user_id, trade_date, user_id)).fetchall()
    return sorted({str(r["code"]) for r in rows})


def _gap_pct(quote: dict) -> float | None:
    open_ = _num(quote.get("open"))
    last_close = _num(quote.get("last_close"))
    if open_ and open_ > 0 and last_close and last_close > 0:
        return round((open_ / last_close - 1) * 100, 2)
    return None


def _buy_point_rules(statuses: list[dict], allowed: dict[str, bool]) -> list[dict]:
    """买点规则 = S1 回踩线 + 买入区间下沿线；其余线不参与买点分类。

    S2/MA5/区间上沿不是买点；它们 fired 不能让页面显示买点已确认或已提醒。
    观察池 S2 的破位由独立的“今天别碰”风险动作处理，持仓 S2 走卖出提醒。
    """
    return [
        s for s in statuses
        if (s.get("line") == "s1" and allowed["s1"])
        or (
            s.get("line") == "buy_zone"
            and s.get("direction") == "touch"
            and allowed["buy_zone"]
        )
    ]


def classify_stock_plan(
    role: str,
    levels: dict,
    quote: dict | None,
    now: datetime,
    statuses: list[dict] | None = None,
) -> dict:
    """Pure stock-plan classification from current quote + rule state."""
    statuses = statuses or []
    price = _quote_price(quote)
    s1 = _as_float(levels.get("s1"))
    s2 = _as_float(levels.get("s2"))
    ma5 = _as_float(levels.get("ma5"))
    buy_lo = _as_float(levels.get("buy_lo"))
    buy_hi = _as_float(levels.get("buy_hi"))
    tol = max(
        [float(s.get("tolerance") or DEFAULT_TOLERANCE) for s in statuses]
        or [DEFAULT_TOLERANCE])
    allowed = _buy_line_allowed(levels, tol)
    # 买点价位：风险优先。下沿明显高于 S1 时只认下沿；S1 贴着 S2 时不再
    # 把同一价位同时说成买点和失效线。
    supports: list[float] = []
    if allowed["buy_zone"] and buy_lo is not None:
        supports.append(buy_lo)
    if (allowed["s1"] and s1 is not None
            and not any(_same_price(s1, level, tol) for level in supports)):
        supports.append(s1)
    buy_rules = _buy_point_rules(statuses, allowed)
    progress_rules = buy_rules or statuses
    confirm_bars = max(
        [int(s.get("confirm_bars") or 1) for s in progress_rules] or [2])
    confirmed_bars = max(
        [int(s.get("confirmed_bars") or 0) for s in progress_rules] or [0])
    watching_at = next(
        (s.get("watching_at") for s in progress_rules if s.get("watching_at")), None)
    fired = [s for s in buy_rules if s.get("status") == "fired"]
    watched = [s for s in buy_rules if s.get("status") == "watching"]

    def out(category: str, label: str, reason: str, next_action: str) -> dict:
        return {
            "category": category,
            "label": label,
            "reason": reason,
            "next_action": next_action,
            "confirm_bars": confirm_bars,
            "confirmed_bars": confirmed_bars,
            "watching_at": watching_at,
        }

    # 现价贴近任一买点价位（容差带内）即算入带
    supports_near = price is not None and any(
        abs(price - lv) <= lv * tol for lv in supports)

    if price is None:
        return out("data_pending", "数据待确认", "暂无有效当日行情", "稍后刷新")
    if not any(v is not None for v in (s1, s2, ma5, buy_lo, buy_hi)):
        return out("data_pending", "数据待确认", "当前没有可用价位",
                   "等待日报或持仓给出价位")

    if role == "holding":
        if s2 is not None and price <= s2 * (1 - tol):
            return out("sell", "该走了", "已跌破最后一道线", "按纪律退出或显著降低仓位")
        if ma5 is not None and price <= ma5 * (1 - tol):
            return out("reduce", "先减一点", "已跌破减仓线，但还没到最后一道线",
                       "反弹时先减一点，不补仓")
        if supports_near:
            if fired:
                return out("add", "可加仓", "回到支撑附近且今日已有确认记录",
                           "结合现有仓位考虑加仓")
            progress = f"（{confirmed_bars}/{confirm_bars}）" if watched else ""
            return out("add", "可加仓", f"回到买点价附近{progress}",
                       "等待分钟站稳确认后考虑加仓")
        return out("hold", "拿着", "还没到加仓价，也没跌破防线", "继续持有并观察")

    gap_limit = _as_float(levels.get("gap_limit"))
    gap_value = _gap_pct(quote or {})
    upper = buy_hi or (max(supports) if supports else None)
    if s2 is not None and price <= s2 * (1 - tol):
        return out("avoid", "今天别碰", "已跌破最后一道线", "今日不参与，等待重新企稳")
    if (gap_limit is not None and gap_value is not None and gap_value > gap_limit
            and upper is not None and price > upper * (1 + tol)):
        return out("avoid", "不考虑区",
                   f"高开 {gap_value:+.1f}% 超过不追阈值 {gap_limit:g}%",
                   "冲高不追，等待回落到有效区间")
    if supports_near:
        if fired:
            return out("buy_signal", "可以买第一批", "第一批买点已确认",
                       "记录成交后同步持仓")
        if watched:
            return out(
                "pending_buy", "到价观察",
                f"已到买点价附近，等待连续 {confirm_bars} 分钟站稳"
                f"（{confirmed_bars}/{confirm_bars}）",
                "等站稳再买，不追一瞬间的冲高",
            )
        return out("pending_buy", "到价观察", "已到买点价附近",
                   "等待分钟站稳确认")
    same_buy_and_stop = (
        s2 is not None
        and not supports
        and any(_same_price(level, s2, tol) for level in (s1, buy_lo)
                if level is not None)
    )
    if same_buy_and_stop:
        line_text = f"{s2:.2f}"
        above = price > s2 * (1 + tol)
        return out(
            "wait", "先等",
            f"买点价和最后一道线都在 {line_text}，"
            + ("现在在上面，跌破就不碰" if above else "站上再看，跌破就不碰"),
            f"守住 {line_text} 再看" if above else f"站上 {line_text} 再看",
        )
    if fired:
        return out("wait", "先等", "今天第一批买点已提醒，现价已离开买点附近",
                   "保留提醒记录，继续观察")
    if upper is not None and price > upper:
        return out("wait", "先等", "现价还在买点上方", "继续观察回踩")
    if buy_lo is not None and price > buy_lo * (1 + tol):
        return out("wait", "先等", "现价在买入区间内，还没到区间下沿",
                   "等待回踩区间下沿站稳")
    return out("wait", "先等", "还没到有效买点", "继续观察回踩")


PLAN_CATEGORY_ORDER = {
    "sell": 0, "reduce": 1, "add": 2, "buy_signal": 3, "pending_buy": 4,
    "hold": 5, "avoid": 6, "wait": 7, "data_pending": 8,
}


def _plan_notified_labels(role: str, events: list[dict]) -> list[str]:
    labels: list[str] = []
    for event in events:
        if int(event.get("confirmed") or 0) != 1:
            continue
        line = event.get("line")
        direction = event.get("direction")
        if role == "holding":
            if line in ("s1", "buy_zone") and direction == "touch":
                label = "加仓点"
            elif line == "ma5":
                label = "减仓警戒"
            elif line == "s2":
                label = "卖出点"
            else:
                continue
        else:
            if line == "s1" or (line == "buy_zone" and direction == "touch"):
                label = "第一批买点"
            elif line == "s2" and direction == "break_below":
                label = "最后一道线"
            else:
                continue
        if label not in labels:
            labels.append(label)
    return labels


def plan_action_kind(role: str, line: str, direction: str) -> str:
    """Single action taxonomy shared by persisted events and the dashboard."""
    if role == "holding":
        if line == "s2":
            return "sell"
        if line == "ma5":
            return "reduce"
        if line == "s1" or (line == "buy_zone" and direction == "touch"):
            return "add"
        return "custom"
    if role == "journal":
        if line == "s1" or (line == "buy_zone" and direction == "touch"):
            return "open"
        if line == "s2" and direction == "break_below":
            return "avoid"
        return "custom"
    return "custom"


def build_stock_plans(
    trade_date: str,
    user_id: int,
    quotes: dict | None = None,
    *,
    now: datetime | None = None,
    quote_fn=None,
) -> list[dict]:
    """Merge membership + rules into one holding-or-watch plan per stock."""
    date.fromisoformat(trade_date)
    moment = _localize(now) if now is not None else datetime.now(SHANGHAI)
    sources = get_plan_sources(trade_date, user_id)
    rules = get_rules(trade_date, user_id)
    holding_rows = [
        row for row in _holding_rows(user_id) if int(row["user_id"]) == user_id
    ]
    holding_codes = {row["code"] for row in holding_rows}
    holding_positions: dict[str, dict] = {}
    for row in holding_rows:
        shares = _as_float(row.get("shares")) or 0.0
        cost = _as_float(row.get("cost")) or 0.0
        position = holding_positions.setdefault(
            row["code"], {"shares": 0.0, "cost_value": 0.0})
        position["shares"] += shares
        position["cost_value"] += cost * shares
    availability = (
        portfolio.holding_availability(user_id, trade_date, tuple(holding_codes))
        if holding_codes else {}
    )

    grouped_sources: dict[str, list[dict]] = {}
    for source in sources:
        if source["source"] == "holding" and source["code"] not in holding_codes:
            continue
        grouped_sources.setdefault(source["code"], []).append(source)

    members: dict[str, dict] = {}
    for code, items in grouped_sources.items():
        role = "holding" if code in holding_codes else "journal"
        by_source = {item["source"]: item for item in items}
        if role == "holding":
            owner = "holding"
        elif "journal" in by_source:
            owner = "journal"
        else:
            owner = "manual"
        # A holding whose source row has not been reconciled yet can still use
        # its journal levels as the same-day fallback.
        selected = by_source.get(owner) or by_source.get("journal") or items[0]
        members[code] = {
            "code": code,
            "name": selected["name"],
            "role": role,
            "member_source": selected["source"],
            "plan_owner": owner,
            "gap_limit": _as_float(selected.get("gap_pct")),
            "levels": dict(selected.get("levels") or {}),
            "invalid_reason": selected.get("invalid_reason") or "",
        }
    # Compatibility for databases whose rules predate alert_plan_sources. This
    # must run per code, not only when the whole table is empty: a holding sync
    # can populate one member while legacy journal rules still need recovery.
    for rule in rules:
        if rule["source"] not in ("journal", "holding") and not (
                rule["source"] == "manual" and int(rule.get("plan_managed") or 0) == 1):
            continue
        code = rule["code"]
        role = "holding" if code in holding_codes else "journal"
        owner = role if role == "holding" else rule["source"]
        if owner == "holding" and rule["source"] != "holding":
            owner = rule["source"]
        members.setdefault(code, {
            "code": code, "name": rule["name"], "role": role,
            "member_source": rule["source"], "plan_owner": owner,
            "gap_limit": None, "levels": {}, "invalid_reason": "",
        })

    # Re-resolve ownership after legacy recovery as well. A manual source row
    # must not hide an older journal rule, and a current holding always wins.
    for code, member in members.items():
        if code in holding_codes:
            member["role"] = "holding"
            member["plan_owner"] = "holding"
        elif any(
                rule["code"] == code and rule["source"] == "journal"
                for rule in rules):
            member["plan_owner"] = "journal"

    if not members:
        return []
    codes = sorted(members)
    if quotes is None:
        fetch = quote_fn or quotes_snapshot
        quotes = fetch(tuple(codes))
    all_events = get_events(trade_date, user_id=user_id)
    plans: list[dict] = []
    for code in codes:
        member = members[code]
        role = member["role"]
        owner = member.get("plan_owner") or role
        role_rules = [
            r for r in rules
            if r["code"] == code and r["source"] == owner
            and (owner != "manual" or int(r.get("plan_managed") or 0) == 1)
        ]
        if role == "holding" and not role_rules:
            role_rules = [
                r for r in rules if r["code"] == code and r["source"] == "journal"]
        levels = {
            key: _as_float(member["levels"].get(key))
            for key in ("s1", "s2", "ma5", "buy_lo", "buy_hi")
            if _as_float(member["levels"].get(key)) is not None
        }
        for rule in role_rules:
            line = rule["line"]
            direction = rule["direction"]
            if line in ("s1", "s2", "ma5"):
                levels[line] = float(rule["price_level"])
            elif line == "buy_zone" and direction == "touch":
                levels["buy_lo"] = float(rule["price_level"])
            elif line == "buy_zone" and direction == "cross_above":
                levels["buy_hi"] = float(rule["price_level"])
        if member.get("gap_limit") is not None:
            levels["gap_limit"] = member["gap_limit"]
        quote = quotes.get(code) if isinstance(quotes, dict) else None
        price = _quote_price(quote)
        position = None
        if role == "holding" and code in holding_positions:
            held = holding_positions[code]
            shares = float(held["shares"])
            avg_cost = (
                float(held["cost_value"]) / shares if shares > 0 else None)
            t1 = availability.get(code) or {}
            sellable = float(t1.get("sellable_shares") or 0)
            locked = float(t1.get("locked_shares") or 0)
            position = {
                "shares": round(shares, 2),
                "avg_cost": round(avg_cost, 3) if avg_cost is not None else None,
                "market_value": round(price * shares, 2) if price is not None else None,
                "today_buy_shares": round(
                    float(t1.get("today_buy_shares") or 0), 2),
                "sellable_shares": round(sellable, 2),
                "locked_shares": round(locked, 2),
                "t1_locked": bool(t1.get("t1_locked")) or locked > 0,
            }
        invalid_reason = member.get("invalid_reason") or ""
        if invalid_reason:
            classification = {
                "category": "data_pending", "label": "数据待确认",
                "reason": f"支撑位校验失败：{invalid_reason}",
                "next_action": "暂不操作，等待规则修正",
                "confirm_bars": 2, "confirmed_bars": 0, "watching_at": None,
            }
        else:
            classification = classify_stock_plan(
                role, levels, quote, moment, role_rules)
        events = [e for e in all_events if e["code"] == code]
        plans.append({
            "code": code,
            "name": str((quote or {}).get("name") or member["name"] or code),
            "role": role,
            "role_label": "持仓计划" if role == "holding" else "观察计划",
            "plan_owner": owner,
            "position": position,
            **classification,
            "price": price,
            "change_pct": _num((quote or {}).get("change_pct")),
            "open": _num((quote or {}).get("open")),
            "last_close": _num((quote or {}).get("last_close")),
            "gap_pct": _gap_pct(quote or {}),
            "gap_limit": member.get("gap_limit"),
            "levels": levels,
            "invalid_reason": invalid_reason,
            "rule_ids": [int(r["id"]) for r in role_rules],
            "notified_today": _plan_notified_labels(role, events),
        })
    plans.sort(key=lambda p: (
        0 if p["role"] == "holding" else 1,
        PLAN_CATEGORY_ORDER.get(p["category"], 99),
        p["code"],
    ))
    return plans


def plan_summary(plans: list[dict]) -> dict:
    return {
        "holding_count": sum(1 for p in plans if p["role"] == "holding"),
        "watchlist_count": sum(1 for p in plans if p["role"] == "journal"),
        "data_pending_count": sum(1 for p in plans if p["category"] == "data_pending"),
    }


_EVENT_COLUMNS = (
    "id, rule_id, user_id, code, name, trade_date, line, direction, price_level, "
    "fired_price, fired_at, context_json, channel, delivered, confirmed"
)


def get_events(trade_date: str, code: str | None = None, user_id: int | None = None) -> list[dict]:
    """按日期（可选代码）查触发事件，时间倒序，供时间线/复盘。"""
    date.fromisoformat(trade_date)
    init_db()
    sql = f"SELECT {_EVENT_COLUMNS} FROM alert_events WHERE trade_date=?"
    params: list = [trade_date]
    if code:
        sql += " AND code=?"
        params.append(astock.normalize_code(code))
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    sql += " ORDER BY fired_at DESC, id DESC"
    with db.get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def claim_auction_digest(
    user_id: int, trade_date: str, slot: str, title: str, body: str
) -> int | None:
    """抢占一个竞价汇总发送槽；唯一键保证进程重启也不会重复推送。"""
    init_db()
    try:
        with db.get_conn() as conn:
            cur = conn.execute(
                """INSERT INTO alert_auction_digests (
                       user_id, trade_date, slot, title, body, created_at)
                   VALUES (?,?,?,?,?,datetime('now'))""",
                (user_id, trade_date, slot, title, body))
            return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        return None


def complete_auction_digest(digest_id: int, delivered: bool) -> None:
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE alert_auction_digests"
            " SET delivered=?, delivered_at=CASE WHEN ? THEN datetime('now') ELSE NULL END"
            " WHERE id=?",
            (1 if delivered else 0, 1 if delivered else 0, digest_id))


# ═══════════════════════════════════════════════════════════════════════
# M2 判定纯函数（时间/数据全部可注入，不打外网）
# ═══════════════════════════════════════════════════════════════════════

SHANGHAI = ZoneInfo("Asia/Shanghai")

# 引擎节奏：tick 与盯盘专用 TTL_ALERTS 对齐，不改全局 TTL_REALTIME；
# 08:55 是每日 journal 同步时刻；
# 15:00 收盘后既不评估也不同步（当日 journal 15:10 才落盘，收盘后再同步
# 会用 T 日 journal 覆写 T 日已评估完的规则，污染复盘记录）。
TICK_INTERVAL = float(TTL_ALERTS)
SYNC_AT = time(8, 55)
SESSION_END = time(15, 0)

# 集合竞价汇总节点：09:20 进入不可撤单阶段后的首个可信快照；
# 09:25 后多等 8 秒，取撮合完成后的定盘价。只做汇总提醒，不参与常规触线状态机。
AUCTION_ALERT_SLOTS = (
    (time(9, 20, 5), "09:20"),
    (time(9, 25, 8), "09:25"),
)
AUCTION_ALERT_GRACE_SECONDS = 90
AUCTION_DIGEST_MAX_LINES = 15

# M3 推送节奏（PRD R4 防骚扰预算）：同 tick 同股合并为一条；跨 tick 同股
# 60 秒推送冷却（冷却期内新事件照常落库但 delivered=0）；单股单日上限 3 条。
PUSH_COOLDOWN_SECONDS = 60.0
PUSH_DAILY_CAP = 3

# evaluate_tick 的动作
ACTION_FIRE = "fire"    # 本 tick 即可触发（tick 确认类穿透/入带）
ACTION_WATCH = "watch"  # 入带，转 watching 等分钟确认
ACTION_HOLD = "hold"    # 未命中，保持现状
ACTION_SKIP = "skip"    # 停牌/无行情/数据不可用，本 tick 不判
# evaluate_minute 的动作（只对 watching 规则有意义）
ACTION_CONFIRM = "confirm"  # 最新已完成分钟 bar 收盘复核仍在带内 → 触发
ACTION_LEAVE = "leave"      # 分钟 bar 收盘离开带宽 → 否决回 armed

Action = str


def _localize(value: datetime) -> datetime:
    """统一到上海时区；naive 视作上海本地时间（与 sector_flow 惯例一致）。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=SHANGHAI)
    return value.astimezone(SHANGHAI)


def is_trading_now(dt: datetime) -> bool:
    """后端版交易时段判定：周一至五 9:30≤t<11:30、13:00≤t<15:00。

    刻意从 9:30 起评（前端 lib/trading.ts 的 9:25 竞价口径不用于引擎，
    防集合竞价撮合价的长针幽灵触发）；11:30/15:00 整点即收市不再评。
    """
    dt = _localize(dt)
    if dt.weekday() >= 5:
        return False
    t = dt.time().replace(tzinfo=None)
    return time(9, 30) <= t < time(11, 30) or time(13, 0) <= t < time(15, 0)


def auction_alert_slot(dt: datetime) -> str | None:
    """当前时刻落在哪个竞价提醒节点；工作日且只有 90 秒补偿窗口内返回槽位。"""
    dt = _localize(dt)
    if dt.weekday() >= 5:
        return None
    for at, slot in AUCTION_ALERT_SLOTS:
        due = datetime.combine(dt.date(), at, tzinfo=SHANGHAI)
        if due <= dt < due + timedelta(seconds=AUCTION_ALERT_GRACE_SECONDS):
            return slot
    return None


def _hit(price: float, rule: dict) -> bool:
    """方向级命中判定（容差带，见 docs/智能盯盘预警设计.md 第四节）。

    - break_below：快照穿透容差才算破位（贴线抖动不算）；
    - touch：|现价−线位| ≤ 线位×容差；
    - cross_above：站上线位且未超出容差带（price≥level 且 price−level ≤ level×容差）。
    """
    level = float(rule["price_level"])
    tol = float(rule.get("tolerance") or 0.0)
    direction = rule.get("direction")
    if direction == "break_below":
        return price <= level * (1 - tol)
    if direction == "touch":
        return abs(price - level) <= level * tol
    if direction == "cross_above":
        return level <= price <= level * (1 + tol)
    return False


def _quote_price(quote) -> float | None:
    """从腾讯快照取有效现价；停牌（无行情/price 为 0/非法）返回 None。"""
    if not isinstance(quote, dict):
        return None
    try:
        price = float(quote.get("price"))
    except (TypeError, ValueError):
        return None
    return price if price > 0 else None


def is_stale_quote(quote, trade_date: str) -> bool:
    """节假日上游停在上个交易日：quote_time（yyyymmddHHMMSS）日期非当日视为停牌。"""
    if not isinstance(quote, dict):
        return False
    digits = re.sub(r"\D", "", str(quote.get("quote_time") or ""))
    if len(digits) < 8:
        return False  # 解析不出时间戳时不误杀（按新鲜处理）
    return digits[:8] != trade_date.replace("-", "")


def evaluate_tick(rule: dict, quote) -> Action:
    """快照级判定：break 穿透即 fire（tick 确认类），touch/cross 入带转 watch。

    quote 为 None/无有效价（停牌、行情缺失、非当日快照）→ skip。
    涨跌幅线（line='pct'）单独口径：按当日涨跌幅百分数判定，越过阈值即
    fire（挂规则时已越阈 → 下个 tick 立即触发，信息真实属预期行为）。
    """
    price = _quote_price(quote)
    if price is None:
        return ACTION_SKIP
    if rule.get("line") == "pct":
        change = _num(quote.get("change_pct")) if isinstance(quote, dict) else None
        if change is None:
            return ACTION_SKIP
        threshold = abs(float(rule["price_level"]))
        hit = (change <= -threshold if rule.get("direction") == "break_below"
               else change >= threshold)
        return ACTION_FIRE if hit else ACTION_HOLD
    if not _hit(price, rule):
        return ACTION_HOLD
    return ACTION_FIRE if rule.get("confirm") == "tick" else ACTION_WATCH


def latest_completed_bar(intraday_points, now: datetime) -> dict | None:
    """分时序列里最新**已完成**的分钟 bar。

    腾讯分时含当前未走完的分钟（label=HH:MM 的 bar 覆盖 HH:MM:00–59，
    在 HH:MM+1 之后才算完成，如 9:30 的 bar 9:31 后完成）；午休时上午的
    11:30 bar 对 13:00 后的复核同样是已完成 bar。
    """
    if not intraday_points:
        return None
    current = _localize(now).strftime("%H:%M")
    for point in reversed(intraday_points):
        if str(point.get("time") or "") < current:
            price = _as_float(point.get("price"))
            if price is not None and price > 0:
                return point
    return None


def minute_confirmation_state(rule: dict, intraday_points, now: datetime) -> dict:
    """Count consecutive completed bars that keep a touch rule inside its band."""
    if not intraday_points:
        return {"action": ACTION_SKIP, "confirmed_bars": 0, "bars": []}
    moment = _localize(now)
    current = moment.strftime("%H:%M")
    completed: list[dict] = []
    for point in intraday_points:
        label = str(point.get("time") or "")
        price = _as_float(point.get("price"))
        if label >= current or price is None or price <= 0:
            continue
        completed.append(point)
    if not completed:
        return {"action": ACTION_SKIP, "confirmed_bars": 0, "bars": []}

    watching_at = rule.get("watching_at")
    if watching_at:
        try:
            watched = _localize(datetime.fromisoformat(str(watching_at)))
        except ValueError:
            watched = None
    else:
        watched = None
    candidates: list[dict] = []
    for point in completed:
        label = str(point.get("time") or "")
        try:
            hh, mm = (int(part) for part in label.split(":", 1))
            end = datetime.combine(moment.date(), time(hh, mm), tzinfo=SHANGHAI) \
                + timedelta(minutes=1)
        except (TypeError, ValueError):
            continue
        if watched is None or end > watched:
            candidates.append(point)
    if watched is None:
        candidates = completed[-1:]
    if not candidates:
        return {"action": ACTION_SKIP, "confirmed_bars": 0, "bars": []}

    target = max(int(rule.get("confirm_bars") or 1), 1)
    tol = float(rule.get("tolerance") or DEFAULT_TOLERANCE)
    direction = rule.get("direction")
    level = float(rule["price_level"])
    buy_hi = _as_float(rule.get("buy_hi"))
    s2 = _as_float(rule.get("s2"))
    valid: list[dict] = []
    for point in candidates:
        close = float(point["price"])
        if direction == "touch":
            if s2 is not None and close <= s2 * (1 - tol):
                return {"action": ACTION_LEAVE, "confirmed_bars": 0, "bars": valid}
            if close < level * (1 - tol):
                return {"action": ACTION_LEAVE, "confirmed_bars": 0, "bars": valid}
            upper = (buy_hi if buy_hi is not None else level) * (1 + tol)
            if close > upper:
                return {"action": ACTION_LEAVE, "confirmed_bars": 0, "bars": valid}
        elif not _hit(close, rule):
            return {"action": ACTION_LEAVE, "confirmed_bars": 0, "bars": valid}
        valid.append(point)
        if len(valid) >= target:
            return {
                "action": ACTION_CONFIRM,
                "confirmed_bars": len(valid),
                "bars": valid,
            }
    return {"action": ACTION_SKIP, "confirmed_bars": len(valid), "bars": valid}


def evaluate_minute(rule: dict, intraday_points, now: datetime) -> Action:
    """Minute confirmation using consecutive completed bars.

    Rules without ``confirm_bars`` keep the legacy one-bar behavior. Automatic
    support rules default to two bars and expose progress through
    ``confirmed_bars``.
    """
    return minute_confirmation_state(rule, intraday_points, now)["action"]


def get_active_rules(trade_date: str, user_id: int | None = None) -> list[dict]:
    """Active rules after enforcing current holding identity.

    Journal rules are shadow fallbacks and are masked while the same user/code
    has shares. Holding rules stop immediately after the holding is cleared,
    even before the next explicit sync.
    """
    date.fromisoformat(trade_date)
    init_db()
    sql = (f"SELECT {_RULE_COLUMNS} FROM alert_rules"
           " WHERE trade_date=? AND status IN ('armed','watching')")
    params: list = [trade_date]
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    sql += " ORDER BY code, price_level"
    with db.get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    holding_codes = {
        (int(row["user_id"]), row["code"]) for row in _holding_rows(user_id)
    }
    with db.get_conn() as conn:
        if user_id is None:
            journal_rows = conn.execute(
                """SELECT user_id, code FROM alert_plan_sources
                     WHERE trade_date=? AND source='journal'
                   UNION
                   SELECT user_id, code FROM alert_rules
                     WHERE trade_date=? AND source='journal'""",
                (trade_date, trade_date)).fetchall()
        else:
            journal_rows = conn.execute(
                """SELECT user_id, code FROM alert_plan_sources
                     WHERE trade_date=? AND source='journal' AND user_id=?
                   UNION
                   SELECT user_id, code FROM alert_rules
                     WHERE trade_date=? AND source='journal' AND user_id=?""",
                (trade_date, user_id, trade_date, user_id)).fetchall()
    journal_codes = {(int(row["user_id"]), row["code"]) for row in journal_rows}
    active: list[dict] = []
    for row in rows:
        item = dict(row)
        key = (int(item["user_id"]), item["code"])
        if item["source"] == "manual":
            if int(item.get("plan_managed") or 0) == 0:
                active.append(item)
            elif key not in holding_codes and key not in journal_codes:
                active.append(item)
        elif item["source"] == "holding" and key in holding_codes:
            active.append(item)
        elif item["source"] == "journal" and key not in holding_codes:
            active.append(item)
    return active


def journal_rules_generated(trade_date: str) -> bool:
    """Whether today's journal bridge already ran (including all-invalid / empty)."""
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            """SELECT 1 FROM alert_sync_runs
               WHERE trade_date=? AND source='journal'
               UNION ALL
               SELECT 1 FROM alert_rules
               WHERE trade_date=? AND source='journal'
               LIMIT 1""",
            (trade_date, trade_date)).fetchone()
    return row is not None


# ═══════════════════════════════════════════════════════════════════════
# M4 手动规则 CRUD + 跨日重挂（PRD R2/R7）
# ═══════════════════════════════════════════════════════════════════════

# 自设规则 direction → confirm：跌破穿透即触发（tick），触及/涨破需分钟复核
_MANUAL_CONFIRM = {"break_below": "tick", "touch": "minute", "cross_above": "minute"}

# 手动规则可用的线型（M5 + V2）：线型线 s1/s2/ma5 按观察池语义推导方向/确认，
# pct 为涨跌幅阈值线（V2），custom 自选
_MANUAL_LINES = ("s1", "s2", "ma5", "pct", "custom")


class RuleError(Exception):
    """规则写操作的可预期失败；status_code 供 router 映射 HTTP 状态。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _get_rule(rule_id: int) -> dict | None:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            f"SELECT {_RULE_COLUMNS} FROM alert_rules WHERE id=?", (rule_id,)).fetchone()
    return dict(row) if row else None


def _validate_tolerance(tolerance) -> float:
    """容差校验：缺省 0.25%；显式给出须在 (0, 0.05]，否则 400。"""
    if tolerance is None:
        return DEFAULT_TOLERANCE
    value = _as_float(tolerance)
    if value is None or not 0 < value <= MAX_TOLERANCE:
        raise RuleError("tolerance 必须在 (0, 0.05] 区间（如 0.0025 = 0.25%）")
    return value


def create_manual_rule(*, code: str, name: str = "", line: str = "custom",
                       direction: str | None = None, price_level,
                       tolerance=None, note: str = "", auto_level=None,
                       recurring: bool = True,
                       trade_date: str | None = None,
                       user_id: int = 1) -> tuple[dict, bool]:
    """创建（或幂等返回既有的）当日手动规则，返回 (rule, created)。

    - line ∈ s1/s2/ma5/pct/custom：线型线的
      direction/confirm 按 _LINE_DEFAULTS 推导，显式给出冲突 direction → 400
      （观察池语义不可覆写）；pct 的 direction 必填且只能跌达/涨达（touch 无
      语义）、confirm 恒 tick、容差恒 0（阈值精确判定）、auto_level 恒 0、
      price_level 为阈值百分数且 ≤100；custom 的 direction 必填、confirm 由
      direction 推导（跌破→tick，其余→minute）；
    - auto_level 仅线型线可为 1（每日 08:55 克隆后按最新日K重算线位）；
      custom 无重算语义，恒 0，显式给 1 → 400；
    - 同日同股同线型同方向同价位已存在且非 fired → 原样返回（created=False）；
      仅剩 fired 同键规则时允许再挂一条 armed——引擎不重挂已触发线，但用户
      显式重加是明确的"这个价位今天再看一次"；
    - 校验：code 规范化后须为 6 位、price_level>0、tolerance∈(0,0.05]、
      direction 合法；非法抛 RuleError(400)。
    """
    code = astock.normalize_code(code or "")
    if len(code) != 6:
        raise RuleError("股票代码应为 6 位数字")
    if line not in _MANUAL_LINES:
        raise RuleError("line 只能是 s1 / s2 / ma5 / custom")
    name = str(name or "").strip() or code
    if line == "custom":
        if not direction:
            raise RuleError("自设价（custom）必须指定 direction")
        if direction not in _MANUAL_CONFIRM:
            raise RuleError("direction 只能是 break_below / touch / cross_above")
        if auto_level:
            raise RuleError("auto_level 仅适用于 s1 / s2 / ma5 线型线（自设价无每日重算语义）")
        confirm = _MANUAL_CONFIRM[direction]
        auto_flag = 0
    elif line == "pct":
        if not direction:
            raise RuleError("涨跌幅规则必须指定 direction")
        if direction not in _VERB_BY_PCT:
            raise RuleError("涨跌幅规则的 direction 只能是 break_below（跌达）/ cross_above（涨达）")
        if auto_level:
            raise RuleError("auto_level 仅适用于 s1 / s2 / ma5 线型线（涨跌幅无每日重算语义）")
        confirm = "tick"
        auto_flag = 0
    else:
        default_direction, confirm = _LINE_DEFAULTS[line]
        if direction is None:
            direction = default_direction
        elif direction != default_direction:
            raise RuleError(
                f"{line} 线型的方向固定为 {default_direction}（观察池语义），不接受 {direction}")
        if auto_level not in (None, 0, 1):
            raise RuleError("auto_level 只能是 0 或 1")
        auto_flag = 1 if auto_level else 0
    level = _as_float(price_level)
    if level is None or level <= 0:
        raise RuleError("price_level 必须大于 0")
    if line == "pct" and level > PCT_MAX_LEVEL:
        raise RuleError(f"涨跌幅阈值需在 (0, {PCT_MAX_LEVEL:g}]（百分数，如 3 = 3%）")
    tol = _validate_tolerance(tolerance)
    if line == "pct":
        tol = 0.0  # 阈值精确判定，无容差带；入参 tolerance 忽略
    note = str(note or "").strip()
    trade_date = trade_date or datetime.now(SHANGHAI).date().isoformat()
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            f"SELECT {_RULE_COLUMNS} FROM alert_rules"
            " WHERE trade_date=? AND user_id=? AND code=? AND line=?"
            " AND direction=? AND ABS(price_level-?)<1e-9 AND status!='fired'"
            " AND plan_managed=0"
            " LIMIT 1",
            (trade_date, user_id, code, line, direction, level)).fetchone()
        if row is not None:
            return dict(row), False
        cur = conn.execute(
            """INSERT INTO alert_rules (
                   user_id, code, name, source, line, direction, price_level,
                   tolerance, confirm, auto_level, recurring, trade_date, note, created_at)
               VALUES (?,?,?,'manual',?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (user_id, code, name, line, direction, level, tol,
             confirm, auto_flag, 1 if recurring else 0, trade_date, note))
        rule_id = int(cur.lastrowid)
    logger.info("盯盘规则新增：#%d %s %s %s %s %.3f（auto_level=%d recurring=%s）",
                rule_id, code, name, line, direction, level, auto_flag, recurring)
    return _get_rule(rule_id), True


def create_buy_zone_rules(*, code: str, lo, hi, name: str = "",
                          tolerance=None, note: str = "", recurring: bool = True,
                          trade_date: str | None = None,
                          user_id: int = 1) -> list[tuple[dict, bool]]:
    """手动挂买入区间（V2）：一次建两条——下沿 touch/minute + 上沿
    cross_above/minute，语义与 journal 同步的买入区间完全一致（design.md 线型表）。

    校验与幂等同 create_manual_rule：lo/hi>0 且 lo≤hi（下沿大于上沿直接 400，
    手动输入是明确意图不该静默对调）；同键非 fired 已存在则原样返回。
    返回 [(rule, created), (rule, created)]（下沿在前）。
    """
    code = astock.normalize_code(code or "")
    if len(code) != 6:
        raise RuleError("股票代码应为 6 位数字")
    lo_v, hi_v = _as_float(lo), _as_float(hi)
    if lo_v is None or hi_v is None or lo_v <= 0 or hi_v <= 0:
        raise RuleError("买入区间上下沿必须大于 0")
    if lo_v > hi_v:
        raise RuleError("买入区间下沿不能大于上沿")
    name = str(name or "").strip() or code
    tol = _validate_tolerance(tolerance)
    note = str(note or "").strip()
    trade_date = trade_date or datetime.now(SHANGHAI).date().isoformat()
    date.fromisoformat(trade_date)
    init_db()
    out: list[tuple[dict, bool]] = []
    specs = (("touch", lo_v, "minute", "买入区间下沿"),
             ("cross_above", hi_v, "minute", "买入区间上沿"))
    with db.get_conn() as conn:
        for direction, level, confirm, edge in specs:
            row = conn.execute(
                f"SELECT {_RULE_COLUMNS} FROM alert_rules"
                " WHERE trade_date=? AND user_id=? AND code=? AND line='buy_zone'"
                " AND direction=? AND ABS(price_level-?)<1e-9 AND status!='fired'"
                " AND plan_managed=0"
                " LIMIT 1",
                (trade_date, user_id, code, direction, level)).fetchone()
            if row is not None:
                out.append((dict(row), False))
                continue
            cur = conn.execute(
                """INSERT INTO alert_rules (
                       user_id, code, name, source, line, direction, price_level,
                       tolerance, confirm, auto_level, recurring, trade_date, note, created_at)
                   VALUES (?,?,?,'manual','buy_zone',?,?,?,?,0,?,?,?,datetime('now'))""",
                (user_id, code, name, direction, level, tol, confirm,
                 1 if recurring else 0, trade_date, "｜".join(s for s in (edge, note) if s)))
            # 同连接内回读：事务未提交，_get_rule 的新连接看不到本行
            row = conn.execute(
                f"SELECT {_RULE_COLUMNS} FROM alert_rules WHERE id=?",
                (int(cur.lastrowid),)).fetchone()
            out.append((dict(row), True))
    logger.info("盯盘买入区间新增：%s %s %.3f~%.3f（recurring=%s）",
                code, name, lo_v, hi_v, recurring)
    return out


def update_manual_rule(rule_id: int, *, status: str | None = None,
                       tolerance=None, note: str | None = None,
                       price_level=None, direction: str | None = None,
                       recurring=None, materialize_plan: bool = False,
                       user_id: int | None = None) -> dict:
    """manual 规则受限更新：paused↔armed 切换、改 tolerance/note/price_level/
    direction/recurring，返回更新后规则；journal 规则仅允许 status（V2 当日
    静音：静音不删行 → journal_rules_generated 仍真 → 不触发重同步，次日
    全量重建自然恢复），其余字段 403。

    - 手动计划线（plan_managed=1）只有 status 可改；若用户要改价位/备注，
      必须显式 materialize_plan=True。此时规则接管为自定规则
      （plan_managed=0、auto_level=0），之后每日同步不会再生成同键计划线；
    - 改 price_level 即冻结自动线位（auto_level 置 0）：用户改过的线次日
      08:55 克隆重算时不再刷新（recalc_auto_levels 只重算 auto_level=1）；
    - 改 direction 仅 custom 规则允许（线型线/pct 方向是语义本身），confirm
      随 direction 重推导；
    - recurring 切换 仅当日/长期（仅当日规则次日不重挂）；
    - 不存在 404；status 只接受 paused/armed 且仅当当前状态是
      armed/paused——fired 当日终态不重挂，watching 是分钟确认的瞬态。
    """
    rule = _get_rule(rule_id)
    if rule is None or (user_id is not None and rule["user_id"] != user_id):
        raise RuleError("规则不存在", 404)
    is_manual = rule["source"] == "manual"
    plan_managed = is_manual and int(rule.get("plan_managed") or 0) == 1
    custom_manual = is_manual and not plan_managed
    field_updates = (tolerance, note, price_level, direction, recurring)
    if plan_managed and not materialize_plan and any(v is not None for v in field_updates):
        raise RuleError(
            "自动计划线仅支持暂停/恢复；修改价位请先接管为自定规则", 403)
    if not custom_manual and not plan_managed:
        if status is None or any(v is not None for v in
                                 (tolerance, note, price_level, direction, recurring)):
            raise RuleError("自动同步规则仅支持静音/恢复（status）", 403)
    updates: dict[str, object] = {}
    if plan_managed and materialize_plan:
        updates["plan_managed"] = 0
        updates["auto_level"] = 0
        if recurring is None:
            updates["recurring"] = 1
    if status is not None:
        if status not in ("paused", "armed"):
            raise RuleError("status 只能切换为 paused / armed")
        if rule["status"] not in ("paused", "armed"):
            raise RuleError(f"当前状态 {rule['status']} 不可切换（fired 当日不重挂）")
        updates["status"] = status
    if tolerance is not None:
        updates["tolerance"] = _validate_tolerance(tolerance)
    if note is not None:
        updates["note"] = str(note).strip()
    if price_level is not None:
        level = _as_float(price_level)
        if level is None or level <= 0:
            raise RuleError("price_level 必须大于 0")
        updates["price_level"] = level
        updates["auto_level"] = 0  # 用户改过线位即冻结，每日重算不再覆盖
    if direction is not None:
        if rule["line"] != "custom":
            raise RuleError("仅自设价（custom）规则可改方向（线型线方向是语义本身）")
        if direction not in _MANUAL_CONFIRM:
            raise RuleError("direction 只能是 break_below / touch / cross_above")
        updates["direction"] = direction
        updates["confirm"] = _MANUAL_CONFIRM[direction]
    if recurring is not None:
        if not isinstance(recurring, bool):
            raise RuleError("recurring 应为布尔值")
        if not custom_manual and not (plan_managed and materialize_plan):
            raise RuleError("journal 规则当日重建，无有效期语义")
        updates["recurring"] = 1 if recurring else 0
    if not updates:
        raise RuleError("没有可更新的字段（status / tolerance / note / price_level / direction / recurring）")
    with db.get_conn() as conn:
        conn.execute(
            f"UPDATE alert_rules SET {', '.join(f'{k}=?' for k in updates)} WHERE id=?",
            (*updates.values(), rule_id))
    logger.info("盯盘规则更新：#%d %s %s %s%s", rule_id, rule["code"], rule["name"],
                updates, "（自动计划线已接管）" if plan_managed and materialize_plan else "")
    return _get_rule(rule_id)


def delete_manual_rule(rule_id: int, *, user_id: int | None = None) -> None:
    """删除 manual 规则（历史 alert_events 保留，复盘记录不随规则消失）。

    手动计划线（plan_managed=1）删除时写入同键静音，手动成员每日同步不再
    重建这条线；重新添加该股票会清空静音并恢复全套自动参考线。
    """
    rule = _get_rule(rule_id)
    if rule is None or (user_id is not None and rule["user_id"] != user_id):
        raise RuleError("规则不存在", 404)
    if rule["source"] != "manual":
        raise RuleError("自动同步规则不可删除", 403)
    with db.get_conn() as conn:
        if int(rule.get("plan_managed") or 0) == 1:
            conn.execute(
                """INSERT OR IGNORE INTO alert_plan_rule_mutes (
                       user_id, code, line, direction, created_at)
                   VALUES (?,?,?,?,datetime('now'))""",
                (rule["user_id"], rule["code"], rule["line"], rule["direction"]))
        conn.execute("DELETE FROM alert_rules WHERE id=?", (rule_id,))
    logger.info("盯盘规则删除：#%d %s %s %s %.3f", rule_id, rule["code"],
                rule["name"], rule["direction"], rule["price_level"])


def clone_manual_rules(trade_date: str, *, user_id: int | None = None) -> int:
    """manual 规则跨日重挂：把最近一个更早交易日的非 paused manual 规则克隆为
    当日 armed，返回本次新克隆条数。

    - fired 也重挂——自设价位通常长期有效（PRD R2"跨日保留"）；paused 永不
      克隆（用户明确停用，恢复只能当日手工操作或重新添加）；recurring=0
      （V2 仅当日）不克隆——有效期到当日收盘为止；
    - "最近一个更早交易日"而非字面昨日：跨周末/节假日也能从上一交易日取到；
    - 当日已存在同键 manual 规则则跳过——幂等：引擎进程重启后重复调用
      不翻倍，也尊重用户当日已触发的同键规则。幂等键对线型线（s1/s2/ma5）
      不含 price_level：线位会被 recalc 重算或用户 PATCH 改写，按价匹配
      会在"改值后当日重跑 clone"（进程重启形态）时重复插入旧价规则；
      custom 不同价位是合法多档，仍含 price_level；
    - auto_level 原样带走：自动线位规则克隆后由 recalc_auto_levels 刷新
      price_level；用户改过线位（auto_level=0）的规则克隆后保持冻结。
    """
    date.fromisoformat(trade_date)
    init_db()
    uid_sql = " AND user_id=?" if user_id is not None else ""
    with db.get_conn() as conn:
        uid_params: list = [] if user_id is None else [user_id]
        row = conn.execute(
            "SELECT MAX(trade_date) AS d FROM alert_rules"
            f" WHERE source='manual' AND plan_managed=0 AND trade_date<?{uid_sql}",
            [trade_date, *uid_params]).fetchone()
        prev_date = row["d"] if row else None
        if prev_date is None:
            return 0
        sources = conn.execute(
            f"SELECT {_RULE_COLUMNS} FROM alert_rules"
            f" WHERE source='manual' AND plan_managed=0 AND trade_date=? AND status!='paused'"
            f" AND recurring=1{uid_sql}"
            " ORDER BY code, price_level",
            [prev_date, *uid_params]).fetchall()
        cloned = 0
        for r in sources:
            # 幂等键见 docstring：线型线不含价位（同日同股同线型只此一条），
            # custom 含价位（不同价位是合法多档）。
            price_sql = (" AND ABS(price_level-?)<1e-9"
                         if r["line"] == "custom" else "")
            dup_params = [trade_date, r["user_id"], r["code"], r["line"],
                          r["direction"]]
            if r["line"] == "custom":
                dup_params.append(r["price_level"])
            dup = conn.execute(
                "SELECT 1 FROM alert_rules WHERE trade_date=? AND source='manual'"
                " AND plan_managed=0 AND user_id=? AND code=? AND line=? AND direction=?"
                f"{price_sql} LIMIT 1",
                dup_params).fetchone()
            if dup is not None:
                continue
            conn.execute(
                """INSERT INTO alert_rules (
                       user_id, code, name, source, line, direction, price_level,
                       tolerance, confirm, auto_level, trade_date, note, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'))""",
                (r["user_id"], r["code"], r["name"], r["source"], r["line"],
                 r["direction"], r["price_level"], r["tolerance"], r["confirm"],
                 r["auto_level"], trade_date, r["note"]))
            cloned += 1
    if cloned:
        logger.info("盯盘重挂：%s 依据 %s 克隆 %d 条自设规则为今日 armed",
                    trade_date, prev_date, cloned)
    return cloned


# ═══════════════════════════════════════════════════════════════════════
# M5 建议线位（PRD R9/AC6）：按观察池语义计算 + 每日自动重算
# ═══════════════════════════════════════════════════════════════════════

# 建议线位至少需要的日K根数（MA5 要 5 根收盘）
SUGGEST_MIN_BARS = 5


class _KlineUnavailable(Exception):
    """suggest 的日K上游不可用（空 rows）。

    只作 ttl_cache 空结果守卫的内部控制流（quality-guidelines：ttl_cache
    拒绝不了空值，异常不落缓存 → 瞬时失败不被缓存一整个 TTL 窗口），
    suggest_levels 统一转成 ok=False 降级响应。
    """


@ttl_cache(TTL_SLOW)
def _suggest_kline(code: str) -> dict:
    """suggest 用的日K：astock 既有链路（腾讯优先、百度兜底），TTL_SLOW 级缓存。

    日K只有一个"最新已完成 bar"维度且盘后不再变化，1 小时缓存足够新鲜。
    """
    data = astock.stock_kline_with_ma(code)
    if not data.get("rows"):
        raise _KlineUnavailable(code)
    return data


def _daily_bars(rows) -> list[tuple[str, float, float, float, float]]:
    """日K rows → [(date, open, low, high, close)]，剔除缺价或非正价的脏行。

    两条上游（腾讯/百度）的行都是字符串字段字典；字段名对齐
    tencent_kline_with_ma 的 keys（time/open/close/high/low）。
    """
    bars: list[tuple[str, float, float, float, float]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        open_ = _as_float(row.get("open"))
        low_ = _as_float(row.get("low"))
        high_ = _as_float(row.get("high"))
        close_ = _as_float(row.get("close"))
        if not (open_ and low_ and close_):
            continue
        if not high_ or high_ <= 0:
            high_ = max(open_, low_, close_)
        bars.append((str(row.get("time") or "")[:10], open_, low_, high_, close_))
    return bars


def suggest_levels(code: str, *, kline_fn=None, now: datetime | None = None) -> dict:
    """按观察池语义计算建议线位（纯计算，kline 获取走注入参数便于测试）。

    语义严格对齐收盘日报（A股日报/定时任务配置.md step4）：
    - s1 = 最新一根**已完成**日K的开盘价（S1 回踩确认位=当日开盘价）；
    - s2 = 该K最低价（S2 破位警戒=当日最低价）；
    - ma5 = 最近 5 根日K收盘均值；
    - buy_zone = [max(s1, ma5), last_close×0.98]（参考买入区间）；
    - 另返回 last_close/last_date，以及最近 20 根已完成日K的高低区间，
      便于前端绘制价格轴与设置参考线。

    "已完成"：T 日 15:00 收盘前日K里的当日行是进行中的 bar（腾讯盘中即出
    当日行，集合竞价段就有），其 open/low 对盘中语义无效，须剔除——与收盘
    日报 15:10 用完整K算 T+1 线位的口径一致。数据不足（<5 根有效K）、代码
    非法或上游失败 → {ok: False, reason}，表单降级纯手填，不 500。
    """
    code = astock.normalize_code(code or "")
    if len(code) != 6:
        return {"ok": False, "reason": "bad_code", "code": code}
    fetch = kline_fn or _suggest_kline
    try:
        data = fetch(code)
    except Exception:
        logger.warning("建议线位：%s 日K拉取失败", code, exc_info=True)
        return {"ok": False, "reason": "kline_failed", "code": code}
    rows = data.get("rows") if isinstance(data, dict) else None
    if not rows:
        return {"ok": False, "reason": "kline_empty", "code": code}
    bars = _daily_bars(rows)
    moment = _localize(now) if now is not None else datetime.now(SHANGHAI)
    if bars and bars[-1][0] == moment.date().isoformat() and moment.time() < SESSION_END:
        bars.pop()  # 当日 bar 未走完（15:00 前），最新已完成K取前一根
    if len(bars) < SUGGEST_MIN_BARS:
        logger.warning("建议线位：%s 有效日K仅 %d 根（需 %d），不产出建议",
                       code, len(bars), SUGGEST_MIN_BARS)
        return {"ok": False, "reason": "insufficient_bars", "code": code,
                "bars": len(bars)}
    last_date, s1, s2, _, last_close = bars[-1]
    ma5 = sum(b[4] for b in bars[-SUGGEST_MIN_BARS:]) / SUGGEST_MIN_BARS
    recent_bars = bars[-20:]
    return {
        "ok": True, "code": code,
        "s1": round(s1, 2), "s2": round(s2, 2), "ma5": round(ma5, 2),
        "buy_zone": [round(max(s1, ma5), 2), round(last_close * 0.98, 2)],
        "last_close": round(last_close, 2), "last_date": last_date,
        "recent_high": round(max(b[3] for b in recent_bars), 2),
        "recent_low": round(min(b[2] for b in recent_bars), 2),
        "recent_days": len(recent_bars),
    }


def _levels_from_suggestion(result: dict) -> dict:
    levels = {
        key: result[key] for key in ("s1", "s2", "ma5")
        if _as_float(result.get(key)) is not None
    }
    zone = result.get("buy_zone")
    if isinstance(zone, (list, tuple)) and len(zone) == 2:
        levels["buy_lo"] = _as_float(zone[0])
        levels["buy_hi"] = _as_float(zone[1])
    return levels


@ttl_cache(30)
def prior_closes(code: str, today: str) -> tuple[float, ...]:
    """最近 5 根已完成日K的收盘价（旧→新，不含 ``today``），供盘中五日线随现价滚动。

    成功结果由 ``_suggest_kline`` 的 1 小时缓存兜着，这里只是薄包装；日K源故障时
    返回空元组并缓存 30 秒——看板每 5 秒轮询，不能每次都重拉。``today`` 进缓存键，
    跨日后不会沿用前一天「不含当日」的口径。
    """
    code = astock.normalize_code(code or "")
    if len(code) != 6:
        return ()
    try:
        data = _suggest_kline(code)
    except Exception:
        logger.warning("盘中五日线：%s 日K拉取失败，退回计划线位", code, exc_info=True)
        return ()
    closes = tuple(
        close for date, _, _, _, close in _daily_bars(data.get("rows")) if date < today)
    return closes[-5:]


def suggest_intraday_zone(
    role: str,
    levels: dict,
    quote: dict | None,
    prior_closes: tuple[float, ...] = (),
    *,
    tolerance: float = DEFAULT_TOLERANCE,
) -> dict:
    """盘中建议买入区间（纯计算）：下沿 = max(今日开盘价, 五日线含现价)，上沿 = 现价。

    与尾盘筛选热点股的参考买入区间同口径：``[max(S1, MA5), 现价]``，其中 S1 取
    **当日**开盘价、MA5 按「近 4 根已完成日K收盘 + 现价」滚动。日报给的是昨日
    开盘价，和今天的走势脱节，所以盘中另算一份。

    - ``prior_closes`` 不足 4 根时退回计划里的 MA5（昨日值），``ma5_source`` 标明来源。
    - ``status``：
      ``pending``（行情或今日开盘价未出）/ ``unavailable``（没有五日线）/
      ``chase``（观察股高开超过不追阈值且仍在日报区间上方）/
      ``below_low``（现价跌破下沿，不建议）/ ``at_low``（现价贴着下沿，回踩信号）/
      ``active``（现价在区间内）。
    - ``basis`` 记录下沿由谁决定：``open``（今日开盘价）或 ``ma5``（五日线）。
    """
    quote = quote if isinstance(quote, dict) else {}
    price = _quote_price(quote)
    open_ = _num(quote.get("open"))
    open_ = open_ if open_ and open_ > 0 else None
    ma5 = ma5_source = None
    if price is not None and len(prior_closes) >= 4:
        ma5 = (sum(prior_closes[-4:]) + price) / 5
        ma5_source = "live"
    elif price is not None and _as_float(levels.get("ma5")):
        ma5 = _as_float(levels.get("ma5"))
        ma5_source = "plan"
    out = {
        "status": "pending",
        "low": None,
        "high": price,
        "open": open_,
        "ma5": round(ma5, 3) if ma5 is not None else None,
        "ma5_source": ma5_source,
        "basis": None,
        "distance_pct": None,
    }
    if price is None or open_ is None:
        return out
    if ma5 is None:
        out["status"] = "unavailable"
        return out

    low = max(open_, ma5)
    out.update(
        low=round(low, 4),
        basis="open" if open_ >= ma5 else "ma5",
        distance_pct=round((price / low - 1) * 100, 2),
    )
    if role != "holding":
        # 高开不追：与 classify_stock_plan 的 avoid 条件一致——回落到日报区间内才重新有效
        gap_limit = _as_float(levels.get("gap_limit"))
        gap_value = _gap_pct(quote)
        report_upper = (_as_float(levels.get("buy_hi")) or _as_float(levels.get("s1"))
                        or _as_float(levels.get("buy_lo")))
        if (gap_limit is not None and gap_value is not None and gap_value > gap_limit
                and report_upper is not None and price > report_upper * (1 + tolerance)):
            out["status"] = "chase"
            return out
    if price < low * (1 - tolerance):
        out["status"] = "below_low"
    elif price <= low * (1 + tolerance):
        out["status"] = "at_low"
    else:
        out["status"] = "active"
    return out


def sync_manual_members(trade_date: str, *, user_id: int | None = None,
                        kline_fn=None, now: datetime | None = None) -> dict:
    """Project persistent manual members into today's observation-only plan."""
    date.fromisoformat(trade_date)
    init_db()
    params: list = []
    uid_sql = ""
    if user_id is not None:
        uid_sql = " AND user_id=?"
        params.append(user_id)
    with db.get_conn() as conn:
        members = [dict(row) for row in conn.execute(
            "SELECT id, user_id, code, name FROM alert_manual_members"
            f" WHERE removed_at IS NULL{uid_sql} ORDER BY user_id, code", params)]
        if user_id is None:
            user_rows = conn.execute(
                """SELECT user_id FROM alert_manual_members WHERE removed_at IS NULL
                   UNION SELECT user_id FROM alert_plan_sources
                     WHERE trade_date=? AND source='manual'
                   UNION SELECT user_id FROM alert_rules
                     WHERE trade_date=? AND source='manual' AND plan_managed=1""",
                (trade_date, trade_date)).fetchall()
            user_ids = sorted({int(row["user_id"]) for row in user_rows})
        else:
            user_ids = [user_id]
        source_rows = conn.execute(
            "SELECT user_id, code, levels_json, invalid_reason"
            " FROM alert_plan_sources"
            f" WHERE trade_date=? AND source='manual'{uid_sql}",
            [trade_date, *params]).fetchall()
        existing_rules = [dict(row) for row in conn.execute(
            f"SELECT {_RULE_COLUMNS} FROM alert_rules"
            f" WHERE trade_date=? AND source='manual' AND plan_managed=1{uid_sql}",
            [trade_date, *params])]
        manual_rules = [dict(row) for row in conn.execute(
            f"SELECT {_RULE_COLUMNS} FROM alert_rules"
            f" WHERE trade_date=? AND source='manual' AND plan_managed=0{uid_sql}",
            [trade_date, *params])]
        muted_keys = {
            (int(row["user_id"]), row["code"], row["line"], row["direction"])
            for row in conn.execute(
                "SELECT user_id, code, line, direction FROM alert_plan_rule_mutes"
                + (" WHERE user_id=?" if user_id is not None else ""),
                params)
        }

    previous_sources = {
        (int(row["user_id"]), row["code"]): dict(row) for row in source_rows
    }
    grouped: dict[tuple[int, str], dict] = {}
    for member in members:
        code = astock.normalize_code(member["code"])
        if len(code) == 6:
            grouped[(int(member["user_id"]), code)] = member

    desired: dict[tuple[int, str, str, str], RuleDraft] = {}
    resolved_levels: dict[tuple[int, str], dict] = {}
    invalid_codes: set[tuple[int, str]] = set()
    manual_keys = {
        (int(row["user_id"]), row["code"], row["line"], row["direction"])
        for row in manual_rules
    }
    failed = 0
    for key, member in sorted(grouped.items()):
        uid, code = key
        result = suggest_levels(code, kline_fn=kline_fn, now=now)
        levels = _levels_from_suggestion(result) if result.get("ok") else {}
        if not levels:
            previous = previous_sources.get(key)
            try:
                previous_levels = json.loads(previous.get("levels_json") or "{}") \
                    if previous else {}
            except ValueError:
                previous_levels = {}
            if previous and not previous.get("invalid_reason") and previous_levels:
                levels = previous_levels
            else:
                invalid_codes.add(key)
                failed += 1
        resolved_levels[key] = levels
        if key in invalid_codes:
            continue
        for draft in _manual_plan_drafts(code, member["name"] or code, levels):
            rule_key = (uid, code, draft.line, draft.direction)
            if rule_key in manual_keys or rule_key in muted_keys:
                continue
            desired[rule_key] = draft

    inserted = updated = deleted = 0
    with db.get_conn() as conn:
        for uid in user_ids:
            active_for_user = {code for (member_uid, code) in grouped if member_uid == uid}
            stale_sources = conn.execute(
                "SELECT id, code FROM alert_plan_sources"
                " WHERE user_id=? AND trade_date=? AND source='manual'",
                (uid, trade_date)).fetchall()
            for row in stale_sources:
                if row["code"] not in active_for_user:
                    conn.execute("DELETE FROM alert_plan_sources WHERE id=?", (row["id"],))

            for (member_uid, code), member in sorted(grouped.items()):
                if member_uid != uid:
                    continue
                levels = resolved_levels.get((uid, code), {})
                invalid_reason = "kline_unavailable" if (uid, code) in invalid_codes else None
                conn.execute(
                    """INSERT INTO alert_plan_sources (
                           user_id, trade_date, code, name, source, levels_json,
                           invalid_reason, created_at)
                       VALUES (?,?,?,?,'manual',?,?,datetime('now'))
                       ON CONFLICT(user_id, trade_date, code, source) DO UPDATE SET
                         name=excluded.name, levels_json=excluded.levels_json,
                         invalid_reason=excluded.invalid_reason""",
                    (uid, trade_date, code, member["name"] or code,
                     json.dumps(levels, ensure_ascii=False), invalid_reason))

            existing = {
                (int(row["user_id"]), row["code"], row["line"], row["direction"]): row
                for row in existing_rules if int(row["user_id"]) == uid
            }
            for rule_key, draft in sorted(desired.items()):
                rule_uid, code, _, _ = rule_key
                if rule_uid != uid:
                    continue
                old = existing.get(rule_key)
                if old is None:
                    conn.execute(
                        """INSERT INTO alert_rules (
                               user_id, code, name, source, line, direction, price_level,
                               tolerance, confirm, notify, confirm_bars, auto_level,
                               recurring, plan_managed, trade_date, note, created_at)
                           VALUES (?,?,?,'manual',?,?,?,?,?,?,?,0,0,1,?,?,datetime('now'))""",
                        (uid, code, draft.name, draft.line, draft.direction,
                         draft.price_level, DEFAULT_TOLERANCE, draft.confirm,
                         1 if draft.notify else 0, draft.confirm_bars,
                         trade_date, draft.note))
                    inserted += 1
                elif old["status"] == "paused":
                    conn.execute(
                        """UPDATE alert_rules SET name=?, price_level=?, tolerance=?,
                           confirm=?, notify=?, confirm_bars=?, watching_at=NULL,
                           confirmed_bars=0, note=? WHERE id=?""",
                        (draft.name, draft.price_level, DEFAULT_TOLERANCE, draft.confirm,
                         1 if draft.notify else 0, draft.confirm_bars, draft.note,
                         old["id"]))
                    updated += 1
                elif old["status"] not in ("fired", "watching"):
                    conn.execute(
                        """UPDATE alert_rules SET name=?, price_level=?, tolerance=?,
                           confirm=?, notify=?, confirm_bars=?, watching_at=NULL,
                           confirmed_bars=0, note=?, status='armed' WHERE id=?""",
                        (draft.name, draft.price_level, DEFAULT_TOLERANCE, draft.confirm,
                         1 if draft.notify else 0, draft.confirm_bars, draft.note, old["id"]))
                    updated += 1
            for rule_key, old in existing.items():
                if rule_key not in desired:
                    conn.execute("DELETE FROM alert_rules WHERE id=?", (old["id"],))
                    deleted += 1
            _record_sync_run(conn, uid, trade_date, "manual", "synced", {
                "members": len(active_for_user),
                "failed": sum(1 for member_uid, _ in invalid_codes if member_uid == uid),
            })
    return {
        "ok": True, "trade_date": trade_date, "members": len(grouped),
        "inserted": inserted, "updated": updated, "deleted": deleted, "failed": failed,
    }


def manual_members_generated(trade_date: str, user_id: int | None = None) -> bool:
    """Database-backed restart guard for the daily manual-member projection."""
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        if user_id is None:
            rows = conn.execute(
                """SELECT user_id FROM alert_manual_members WHERE removed_at IS NULL
                   EXCEPT
                   SELECT user_id FROM alert_sync_runs
                     WHERE trade_date=? AND source='manual'""",
                (trade_date,)).fetchall()
            return not rows
        else:
            row = conn.execute(
                "SELECT 1 FROM alert_sync_runs"
                " WHERE trade_date=? AND source='manual' AND user_id=?",
                (trade_date, user_id)).fetchone()
            return row is not None


def create_manual_member(code: str, name: str, *, trade_date: str,
                         user_id: int, kline_fn=None) -> dict:
    normalized = astock.normalize_code(code or "")
    if len(normalized) != 6:
        raise RuleError("股票代码应为 6 位数字", 400)
    clean_name = (name or "").strip() or normalized
    init_db()
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM alert_manual_members"
            " WHERE user_id=? AND code=? AND removed_at IS NULL",
            (user_id, normalized)).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO alert_manual_members (user_id, code, name, created_at)"
                " VALUES (?,?,?,datetime('now'))",
                (user_id, normalized, clean_name))
            created = True
        else:
            conn.execute(
                "UPDATE alert_manual_members SET name=? WHERE id=?",
                (clean_name, existing["id"]))
            created = False
        conn.execute(
            "DELETE FROM alert_plan_rule_mutes WHERE user_id=? AND code=?",
            (user_id, normalized))
    sync = sync_manual_members(
        trade_date, user_id=user_id, kline_fn=kline_fn)
    if any(row["code"] == normalized for row in _holding_rows(user_id)):
        sync_holding_rules(trade_date, user_id=user_id, kline_fn=kline_fn)
    return {"ok": True, "created": created,
            "member": {"code": normalized, "name": clean_name, "source": "manual"},
            "sync": sync}


def remove_manual_member(code: str, *, trade_date: str, user_id: int) -> dict:
    """从盯盘彻底移除一只股票：当日不再有任何触发/推送，自设跨日规则连根删。

    - 当日该股全部来源规则（自设/手动成员/journal/holding）删除 → 今天立刻静默；
    - recurring 自设规则（manual plan_managed=0）按「最近更早交易日」跨日克隆，
      只删当日明天仍会复活，必须把该股全部历史自设规则一起删掉；
    - journal/holding 只删当日：它们每个交易日由 journal 同步/持仓重新生成，
      明天不想再有请从收盘日报观察池或持仓里移除（另一个闭环）；
    - 写一条当日 plan_mute 兜底（拦竞价摘要与同步竞态）。
    """
    normalized = astock.normalize_code(code or "")
    if len(normalized) != 6:
        raise RuleError("股票代码应为 6 位数字", 400)
    init_db()
    with db.get_conn() as conn:
        cur = conn.execute(
            "UPDATE alert_manual_members SET removed_at=datetime('now')"
            " WHERE user_id=? AND code=? AND removed_at IS NULL",
            (user_id, normalized))
        conn.execute(
            "DELETE FROM alert_plan_sources"
            " WHERE user_id=? AND trade_date=? AND code=? AND source='manual'",
            (user_id, trade_date, normalized))
        today = conn.execute(
            "SELECT COUNT(*) AS n FROM alert_rules"
            " WHERE user_id=? AND trade_date=? AND code=?",
            (user_id, trade_date, normalized)).fetchone()
        recurring = conn.execute(       # 先计数再删：含当日的全部跨日自设规则
            "SELECT COUNT(*) AS n FROM alert_rules"
            " WHERE user_id=? AND code=? AND source='manual' AND plan_managed=0",
            (user_id, normalized)).fetchone()
        conn.execute(
            "DELETE FROM alert_rules WHERE user_id=? AND trade_date=? AND code=?",
            (user_id, trade_date, normalized))
        conn.execute(
            "DELETE FROM alert_rules"
            " WHERE user_id=? AND code=? AND source='manual' AND plan_managed=0",
            (user_id, normalized))
        conn.execute(
            "DELETE FROM alert_plan_rule_mutes WHERE user_id=? AND code=?",
            (user_id, normalized))
        conn.execute(
            "INSERT OR IGNORE INTO alert_plan_mutes (user_id, trade_date, code, created_at)"
            " VALUES (?,?,?,datetime('now'))",
            (user_id, trade_date, normalized))
    logger.info("盯盘移除：%s user=%s %s 当日规则删 %d 条，跨日自设规则删 %d 条，并写入当日静音",
                trade_date, user_id, normalized, int(today["n"]), int(recurring["n"]))
    return {"ok": True, "removed": cur.rowcount > 0, "code": normalized,
            "today_rules_deleted": int(today["n"]),
            "recurring_rules_deleted": int(recurring["n"]),
            "muted_today": True}


def set_plan_mute(user_id: int, trade_date: str, code: str, muted: bool) -> dict:
    normalized = astock.normalize_code(code or "")
    if len(normalized) != 6:
        raise RuleError("股票代码应为 6 位数字", 400)
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        if muted:
            conn.execute(
                "INSERT OR IGNORE INTO alert_plan_mutes (user_id, trade_date, code, created_at)"
                " VALUES (?,?,?,datetime('now'))", (user_id, trade_date, normalized))
        else:
            conn.execute(
                "DELETE FROM alert_plan_mutes WHERE user_id=? AND trade_date=? AND code=?",
                (user_id, trade_date, normalized))
    return {"ok": True, "code": normalized, "trade_date": trade_date, "muted": muted}


def is_plan_muted(user_id: int, trade_date: str, code: str) -> bool:
    init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM alert_plan_mutes WHERE user_id=? AND trade_date=? AND code=?",
            (user_id, trade_date, code)).fetchone()
    return row is not None


_PUSH_ROLE_OF_RULE = {"holding": "持仓", "journal": "观察池"}


def push_manage_rows(trade_date: str, user_id: int) -> list[dict]:
    """Bark 推送管理视图：今日盯盘池内每只股票的推送来源与状态聚合。

    覆盖全部推送来源：recurring 自设规则（跨日克隆，最易漏管）、手动成员、
    journal 观察池、holding 持仓，外加竞价摘要（按 plan_members）。
    每行给出：来源角色、规则总数/在盯数、是否跨日自设、今日已推送条数、
    最近推送时刻、当日静音状态——「今天到底哪些股票还会响」一眼可见。
    """
    date.fromisoformat(trade_date)
    init_db()
    with db.get_conn() as conn:
        rules = [dict(r) for r in conn.execute(
            f"SELECT {_RULE_COLUMNS} FROM alert_rules"
            " WHERE trade_date=? AND user_id=? ORDER BY code, price_level",
            (trade_date, user_id)).fetchall()]
        sources = [dict(r) for r in conn.execute(
            "SELECT code, name, source FROM alert_plan_sources"
            " WHERE trade_date=? AND user_id=?", (trade_date, user_id)).fetchall()]
        mutes = {r["code"] for r in conn.execute(
            "SELECT code FROM alert_plan_mutes WHERE trade_date=? AND user_id=?",
            (trade_date, user_id)).fetchall()}
        pushed: dict[str, dict] = {}
        for r in conn.execute(
                """SELECT code, COUNT(*) AS n, MAX(fired_at) AS last_at
                   FROM alert_events
                   WHERE trade_date=? AND user_id=? AND delivered=1
                   GROUP BY code""", (trade_date, user_id)).fetchall():
            pushed[r["code"]] = {"count": int(r["n"]), "last_at": r["last_at"]}
    active_keys = {(user_id, r["code"]) for r in get_active_rules(trade_date, user_id)}

    by_code: dict[str, dict] = {}

    def _row(code: str, name: str) -> dict:
        return by_code.setdefault(code, {
            "code": code, "name": name, "roles": [], "rule_total": 0,
            "rule_active": 0, "recurring_manual": False, "pushed_today": 0,
            "last_push_at": None, "muted": code in mutes,
        })

    for r in rules:
        row = _row(r["code"], r["name"])
        row["rule_total"] += 1
        if (user_id, r["code"]) in active_keys:
            row["rule_active"] += 1
        if r["source"] == "manual":
            if int(r.get("plan_managed") or 0) == 0:
                row["recurring_manual"] = True
                role = "自设规则"
            else:
                role = "手动成员"
        else:
            role = _PUSH_ROLE_OF_RULE.get(r["source"], r["source"])
        if role not in row["roles"]:
            row["roles"].append(role)
    for s in sources:      # 竞价摘要按 plan_sources 发，即使规则已 fired/缺失
        row = _row(s["code"], s["name"])
        role = {"holding": "持仓", "journal": "观察池",
                "manual": "手动成员"}.get(s["source"], s["source"])
        if role not in row["roles"]:
            row["roles"].append(role)
    for code, stat in pushed.items():
        if code in by_code:    # 已移除股票的历史推送不入列（规则已删，无管理对象）
            by_code[code]["pushed_today"] = stat["count"]
            by_code[code]["last_push_at"] = stat["last_at"]
    return sorted(by_code.values(),
                  key=lambda r: (-r["pushed_today"], -r["rule_active"], r["code"]))


def recalc_auto_levels(trade_date: str, *, kline_fn=None,
                       user_id: int | None = None) -> dict:
    """当日 auto_level=1 的 manual 线型规则按最新日K重算 price_level。

    每日 08:55 克隆后由引擎调用（to_thread）；按 code 去重每 code 只拉一次
    日K；某股 kline 失败/数据不足 → 该股规则保留旧线位记 WARNING，不中断
    其他股票。只改 price_level、不动 auto_level——重算不是"用户改过"，
    冻结只由 PATCH price_level 触发（update_manual_rule 置 0）。
    """
    date.fromisoformat(trade_date)
    init_db()
    uid_sql = " AND user_id=?" if user_id is not None else ""
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT id, code, line, price_level FROM alert_rules"
            " WHERE trade_date=? AND source='manual' AND auto_level=1"
            f" AND line IN ('s1','s2','ma5'){uid_sql}"
            " ORDER BY code, line",
            [trade_date, *([] if user_id is None else [user_id])]).fetchall()
    if not rows:
        return {"updated": 0, "kept": 0, "codes": 0}
    by_code: dict[str, list] = {}
    for r in rows:
        by_code.setdefault(r["code"], []).append(r)
    updated = kept = 0
    for code in sorted(by_code):
        group = by_code[code]
        result = suggest_levels(code, kline_fn=kline_fn)
        if not result.get("ok"):
            logger.warning("自动线位重算：%s %s 无建议线位（%s），%d 条规则保留旧值",
                           trade_date, code, result.get("reason"), len(group))
            kept += len(group)
            continue
        for r in group:
            new_level = _as_float(result.get(r["line"]))
            if new_level is None or new_level <= 0:
                logger.warning("自动线位重算：%s %s 缺 %s 建议值，保留旧值 %.3f",
                               trade_date, code, r["line"], r["price_level"])
                kept += 1
                continue
            if abs(new_level - float(r["price_level"])) < 1e-9:
                continue  # 建议值未变，不写库（保持 updated 计数=真实变更数）
            with db.get_conn() as conn:
                conn.execute("UPDATE alert_rules SET price_level=? WHERE id=?",
                             (new_level, r["id"]))
            updated += 1
    if updated or kept:
        logger.info("自动线位重算：%s 覆盖 %d 只，更新 %d 条，保留旧值 %d 条",
                    trade_date, len(by_code), updated, kept)
    return {"updated": updated, "kept": kept, "codes": len(by_code)}


# ═══════════════════════════════════════════════════════════════════════
# M2 盯盘引擎（asyncio 常驻，挂在现役 uvicorn 进程里）
# ═══════════════════════════════════════════════════════════════════════

def _num(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out


def _limit_flag(price: float, quote) -> str:
    """涨跌停标注：触线仍报，但上下文要说明（一字板报了也动不了）。"""
    if not isinstance(quote, dict):
        return ""
    up = _num(quote.get("limit_up")) or 0.0
    down = _num(quote.get("limit_down")) or 0.0
    if up and price >= up - 1e-6:
        return "涨停"
    if down and price <= down + 1e-6:
        return "跌停"
    return ""


def _seq_of_day(trade_date: str, code: str, user_id: int | None = None) -> int:
    """该股当日第几次触发（只数 confirmed=1 的，供推送模板「今日第N次」）。"""
    sql = ("SELECT COUNT(*) AS n FROM alert_events"
           " WHERE trade_date=? AND code=? AND confirmed=1")
    params: list = [trade_date, code]
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    with db.get_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    return int(row["n"]) + 1


# ═══════════════════════════════════════════════════════════════════════
# M3 推送模板与防骚扰决策（合并 / 冷却 / 单股日上限）
# ═══════════════════════════════════════════════════════════════════════

# 用户可见名称：内部仍沿用 s1/s2/ma5 作为判定键，但推送与页面只出现
# 「买点线 / 减仓线 / 最后一道线」这类动作语义，避免让用户先理解技术指标名。
_LINE_DISPLAY = {
    "s1": "买点线",
    "s2": "最后一道线",
    "ma5": "减仓线",
    "custom": "自设提醒价",
}
_LEGACY_LINE_DISPLAY = {
    "S1": "买点线",
    "S2": "最后一道线",
    "MA5": "减仓线",
    "回踩买点": "买点线",
    "破位卖点": "最后一道线",
    "趋势卖点": "减仓线",
    "自设价": "自设提醒价",
    "买入区上沿": "买入区间上沿",
    "买入区下沿": "买入区间下沿",
}

# 标题动词与前缀：break（⚠️）与 touch（↓踩 / ↑上穿）两类必须一眼可辨；
# 涨跌幅线动词自带语义（跌幅达/涨幅达），如「⚠️ 平安银行 跌幅达3%」
_VERB_BY_DIRECTION = {"break_below": "破", "touch": "踩", "cross_above": "上穿"}
_VERB_BY_PCT = {"break_below": "跌幅达", "cross_above": "涨幅达"}
_DIRECTION_ORDER = {"break_below": 0, "touch": 1, "cross_above": 2}  # 严重度排序
_PREFIX_BREAK = "⚠️"
# V2 起铃声/冷却/上限/最小级别均读 alert_settings（默认值见 DEFAULT_SETTINGS；
# break 默认 alarm，touch/cross 默认 Bark 默认铃声）


def _severity_key(evt: dict) -> tuple[int, float]:
    """合并推送内的排序：break 在前、同向按价位（标题与正文行序一致）。"""
    return (_DIRECTION_ORDER.get(evt["direction"], 3), evt["level"])



def _line_display(rule: dict) -> str:
    line = rule.get("line")
    if line == "pct":
        return f"{float(rule['price_level']):g}%"
    if line == "buy_zone":
        return "买入区间上沿" if rule.get("direction") == "cross_above" else "买入区间下沿"
    return _LINE_DISPLAY.get(line, "自设提醒价")


def _plain_line_label(value) -> str:
    """历史事件 context 可能保存旧技术名，展示前统一翻译成大白话。"""
    text = str(value or "")
    return _LEGACY_LINE_DISPLAY.get(text, text)


def _next_line_of(rule: dict) -> tuple[str, float] | None:
    """同股下一根更远的未触发线：break/touch 取下方最近、cross_above 取上方最近。

    候选 = 同日同用户同股、armed/watching 的其他规则；自动规则可参考
    同股手动线，手动规则只参考其他手动线，避免把持仓时被屏蔽的 journal
    shadow 线混入用户提示。fired 已触发不算、paused 是用户显式停用；
    pct 线阈值与价位不可比，双向排除；与当前线同价位的线（如 s1 与买入区
    下沿重合）不算"更远"，剔除；该方向上没有更远的线返回 None。
    """
    level = float(rule["price_level"])
    want_above = rule.get("direction") == "cross_above"
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT line, direction, price_level FROM alert_rules"
            " WHERE trade_date=? AND user_id=? AND code=?"
            " AND source IN (?, 'manual')"
            " AND id!=? AND status IN ('armed','watching')"
            " AND line!='pct' AND price_level>0",
            (rule["trade_date"], rule["user_id"], rule["code"], rule["source"],
             rule["id"])).fetchall()
    candidates = [
        (float(r["price_level"]), r)
        for r in rows
        if (float(r["price_level"]) > level) == want_above
        and float(r["price_level"]) != level
    ]
    if not candidates:
        return None
    # 只按价位比较（key=）：sqlite3.Row 不可比较，同价候选不能落进元组比较
    best = (min if want_above else max)(candidates, key=lambda c: c[0])
    return _line_display(dict(best[1])), best[0]


def _push_line(evt: dict, settings: dict | None = None) -> str:
    """单条事件的正文行：
    ``现价 14.02（-2.1%）｜跌破 14.05 就走｜距减仓线 -1.0%｜量比 1.8``。

    settings 缺省 = alert_settings.DEFAULT_SETTINGS（段落可开关；默认除备注外全开）。
    线型字段仍使用内部键，正文统一翻译成“到哪个价、做什么”的大白话。
    """
    cfg = settings or alert_settings.DEFAULT_SETTINGS
    seg_on = cfg["segments"]
    head = f"现价 {evt['price']:.2f}"
    if seg_on["change_pct"] and evt.get("change_pct") is not None:
        head += f"（{evt['change_pct']:+.1f}%）"
    if evt.get("line") == "pct":
        # 涨跌幅线：label=阈值（如 "3%"），行内直接给"跌幅达3%"。
        verb = "跌幅达" if evt["direction"] == "break_below" else "涨幅达"
        segs = [head, f"{verb}{evt['level']:g}%"]
    else:
        line = evt.get("line")
        direction = evt.get("direction")
        level = float(evt["level"])
        role = evt.get("role")
        if role == "holding" and line in ("s1", "buy_zone") and direction == "touch":
            trigger = f"回到 {level:.2f} 附近可加"
        elif role == "holding" and line == "s2" and direction == "break_below":
            trigger = f"跌破 {level:.2f} 就走"
        elif role == "holding" and line == "ma5" and direction == "break_below":
            trigger = f"跌破 {level:.2f} 先减"
        elif role == "journal" and line in ("s1", "buy_zone") and direction == "touch":
            trigger = f"到 {level:.2f} 附近看 2 分钟"
        elif role == "journal" and line == "s2" and direction == "break_below":
            trigger = f"跌破 {level:.2f} 今天不碰"
        elif role == "journal" and line == "ma5" and direction == "break_below":
            trigger = f"跌破 {level:.2f} 先别加"
        elif line == "s1" and direction == "touch":
            trigger = f"到 {level:.2f} 附近了"
        elif line == "s2" and direction == "break_below":
            trigger = f"跌破 {level:.2f} 了"
        elif line == "ma5" and direction == "break_below":
            trigger = f"跌破 {level:.2f} 了"
        elif line == "buy_zone":
            trigger = (
                f"涨到区间上沿 {level:.2f}" if direction == "cross_above"
                else f"到买入区间 {level:.2f}"
            )
        elif direction == "break_below":
            trigger = f"跌破提醒价 {level:.2f}"
        elif direction == "cross_above":
            trigger = f"涨破提醒价 {level:.2f}"
        else:
            trigger = f"触及提醒价 {level:.2f}"
        segs = [head, trigger]
        if role == "holding" and line in ("s2", "ma5") and evt.get("t1_locked"):
            sellable = _as_float(evt.get("sellable_shares")) or 0.0
            locked = _as_float(evt.get("locked_shares")) or 0.0
            if sellable > 0:
                segs.append(
                    f"今日可卖 {sellable:g} 股，今日买入锁定 {locked:g} 股")
            else:
                segs.append(
                    f"今日买入 {locked:g} 股，T+1 锁定，明日可卖")
    if seg_on["next_line"] and evt.get("next_line") and evt.get("dist_pct") is not None:
        segs.append(f"距{_plain_line_label(evt['next_line'])} {evt['dist_pct']:+.1f}%")
    vol = evt.get("vol_ratio")
    if seg_on["vol_ratio"] and vol:
        segs.append(f"量比 {vol:.1f}")
    if seg_on["seq_of_day"]:
        segs.append(f"今日第{evt['seq']}次")
    if seg_on["limit_flag"] and evt.get("limit_flag"):
        segs.append(f"已{evt['limit_flag']}")
    if seg_on["note"] and evt.get("note"):
        segs.append(f"备注 {evt['note']}")
    return "｜".join(segs)


def _verb_of(evt: dict) -> str:
    if evt.get("line") == "pct":
        return _VERB_BY_PCT.get(evt["direction"], "波动达")
    return _VERB_BY_DIRECTION.get(evt["direction"], "触")


def _t1_title_suffix(items: list[dict]) -> str:
    """Say whether today's holding risk alert is executable."""
    locked = next(
        (e for e in items
         if e.get("role") == "holding"
         and e.get("line") in ("s2", "ma5")
         and e.get("t1_locked")),
        None,
    )
    if locked is None:
        return ""
    sellable = _as_float(locked.get("sellable_shares")) or 0.0
    if sellable <= 0:
        return "（今日不可卖）"
    return f"（可卖{sellable:g}股）"


def _push_title(items: list[dict], settings: dict | None = None) -> str:
    """推送标题只说用户下一步该做什么：先减一点 / 到买点附近 / 今天别碰。"""
    cfg = settings or alert_settings.DEFAULT_SETTINGS
    items = sorted(items, key=_severity_key)
    roles = {e.get("role") for e in items if e.get("role")}
    if roles == {"holding"}:
        has_sell = any(e.get("line") == "s2" for e in items)
        has_reduce = any(e.get("line") == "ma5" for e in items)
        has_add = any(
            e.get("line") in ("s1", "buy_zone") and e.get("direction") == "touch"
            for e in items)
        if has_sell:
            prefix, label = "⚠️", "跌破最后一道线"
        elif has_reduce and has_add:
            prefix, label = "⚠️", "先减，别加"
        elif has_reduce:
            prefix, label = "⚠️", "先减一点"
        elif has_add:
            prefix, label = "↓", "到加仓价了"
        else:
            prefix, label = "⚠️", "持仓提醒"
        title = f"{prefix} {items[0]['name']} {label}{_t1_title_suffix(items)}"
        if cfg.get("title_style") == "with_price":
            title += f" @{items[0]['price']:.2f}"
        return title
    if roles == {"journal"}:
        has_break = any(e.get("direction") == "break_below" for e in items)
        prefix, label = ("⚠️", "跌破关键线，今天别碰") if has_break else ("↓", "到买点附近了")
        title = f"{prefix} {items[0]['name']} {label}"
        if cfg.get("title_style") == "with_price":
            title += f" @{items[0]['price']:.2f}"
        return title
    price_items = [e for e in items if e.get("line") != "pct"]
    has_sell = any(e["direction"] == "break_below" for e in price_items)
    has_buy = any(e["direction"] in ("touch", "cross_above") for e in price_items)
    custom_only = bool(price_items) and all(
        e.get("line") in ("custom", None) for e in price_items)
    if has_sell and has_buy:
        prefix, label = "⚠️", "提醒价都到了"
    elif has_sell:
        prefix, label = "⚠️", "跌破提醒价了" if custom_only else "到卖点了"
    elif has_buy:
        only_cross = all(e["direction"] == "cross_above" for e in price_items)
        prefix = "↑" if only_cross else "↓"
        label = "涨到提醒价了" if only_cross and custom_only else (
            "到提醒价了" if custom_only else "到买点了")
    else:
        pct_parts: list[str] = []
        for e in items:
            text = f"{'跌幅达' if e['direction'] == 'break_below' else '涨幅达'}{e['level']:g}%"
            if text not in pct_parts:
                pct_parts.append(text)
        label = "、".join(pct_parts) or "盯盘提醒"
        prefix = "⚠️" if any(e["direction"] == "break_below" for e in items) else "↑"
    if has_sell:
        prefix = _PREFIX_BREAK
    title = f"{prefix} {items[0]['name']} {label}"
    if cfg.get("title_style") == "with_price":
        title += f" @{items[0]['price']:.2f}"
    return title


def _auction_hits(rules: list[dict], quote: dict) -> tuple[list[str], int]:
    """竞价快照命中的大白话标签 + 排序优先级（卖点 0、买点 1、普通 2）。"""
    labels: list[str] = []
    sell = buy = False
    for rule in rules:
        action = evaluate_tick(rule, quote)
        if action not in (ACTION_FIRE, ACTION_WATCH):
            continue
        if rule.get("line") == "pct":
            change = _num(quote.get("change_pct"))
            if change is None:
                continue
            if rule.get("direction") == "break_below":
                sell = True
                labels.append(f"跌幅达{abs(float(rule['price_level'])):g}%")
            else:
                buy = True
                labels.append(f"涨幅达{abs(float(rule['price_level'])):g}%")
        elif rule.get("direction") == "break_below":
            sell = True
            labels.append("到卖点区")
        else:
            buy = True
            labels.append("到买点区")
    deduped = list(dict.fromkeys(labels))
    priority = 0 if sell else (1 if buy else 2)
    return deduped, priority


def build_auction_digest(rules: list[dict], quotes: dict, slot: str) -> dict:
    """单用户的竞价汇总；只读规则与行情，不改变规则状态。"""
    by_code: dict[str, list[dict]] = {}
    for rule in rules:
        by_code.setdefault(rule["code"], []).append(rule)

    rows: list[dict] = []
    missing = 0
    for code, group in by_code.items():
        quote = quotes.get(code)
        price = _quote_price(quote)
        if price is None:
            missing += 1
            continue
        labels, priority = _auction_hits(group, quote)
        change = _num(quote.get("change_pct")) if isinstance(quote, dict) else None
        rows.append({
            "code": code,
            "name": str((quote or {}).get("name") or group[0].get("name") or code),
            "price": price,
            "change_pct": change,
            "labels": labels,
            "priority": priority,
        })
    rows.sort(key=lambda item: (
        item["priority"],
        -abs(item["change_pct"] or 0.0),
        item["code"],
    ))

    lines: list[str] = []
    for item in rows[:AUCTION_DIGEST_MAX_LINES]:
        line = f"{item['name']} {item['price']:.2f}"
        if item["change_pct"] is not None:
            line += f"（{item['change_pct']:+.1f}%）"
        if item["labels"]:
            line += "｜" + "、".join(item["labels"])
        lines.append(line)
    omitted = len(rows) - min(len(rows), AUCTION_DIGEST_MAX_LINES)
    if omitted:
        lines.append(f"另有 {omitted} 只未展开")
    if missing:
        lines.append(f"另有 {missing} 只暂无有效竞价行情")

    phase = "观察" if slot == "09:20" else "定盘"
    title = f"{slot} 集合竞价{phase}｜{len(rows)}只"
    return {
        "title": title,
        "body": "\n".join(lines),
        "stocks": len(rows),
        "missing": missing,
    }


def build_plan_auction_digest(plans: list[dict], slot: str) -> dict:
    """Auction summary from complete stock plans; never truncates members."""
    lines: list[str] = []
    missing = 0
    for plan in plans:
        role = "持仓" if plan.get("role") == "holding" else "观察"
        price = _as_float(plan.get("price"))
        if price is None or price <= 0:
            missing += 1
            lines.append(f"{plan['name']} 暂无有效行情｜{role}｜数据待确认")
            continue
        line = f"{plan['name']} {price:.2f}"
        change = _as_float(plan.get("change_pct"))
        if change is not None:
            line += f"（{change:+.1f}%）"
        open_ = _as_float(plan.get("open"))
        gap = _as_float(plan.get("gap_pct"))
        line += f"｜今开 {open_:.2f}" if open_ is not None else "｜今开 --"
        line += f"｜高开 {gap:+.1f}%" if gap is not None else "｜高开 --"
        line += f"｜{role}｜{plan.get('label') or '数据待确认'}"
        lines.append(line)
    phase = "观察" if slot == "09:20" else "定盘"
    title = f"{slot} 集合竞价{phase}｜{len(plans)}只"
    return {
        "title": title,
        "body": "\n".join(lines),
        "stocks": len(plans),
        "missing": missing,
    }


def _push_stats(trade_date: str, code: str,
                user_id: int | None = None) -> tuple[int, datetime | None]:
    """该股当日已推送条数与最近一次推送时间（防骚扰决策的库内依据，重启安全）。

    合并推送的多个事件共享同一 fired_at，按 DISTINCT fired_at 计为 1 条；
    两次**成功**推送之间必然相隔 ≥60s 冷却，fired_at 必不同值，计数准确。

    只统计 delivered=1：防骚扰预算约束的是"用户实际收到的条数"，推送失败
    不消耗冷却与上限——全部推送失败的股票会一直尝试（首日无记录同理），
    这是刻意行为：失败后的下一个事件仍尝试推送可自愈瞬时故障，且尝试
    次数天然有界（单规则当日最多触发一次，不是每 tick 重试）。

    持仓的减仓/卖出提醒在外呼决策时不受冷却与上限约束（见 _push_one）；
    这里仍返回真实统计值，只作为决策依据，不改变计数口径。
    """
    sql = ("SELECT COUNT(DISTINCT fired_at) AS n, MAX(fired_at) AS last"
           " FROM alert_events WHERE trade_date=? AND code=? AND delivered=1")
    params: list = [trade_date, code]
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    with db.get_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    last = None
    raw = row["last"] if row else None
    if raw:
        try:
            # 兼容历史/手插的 naive 时间串（引擎写入的都是带时区 ISO）
            last = _localize(datetime.fromisoformat(raw))
        except ValueError:
            last = None
    return int(row["n"]) if row else 0, last


# ═══════════════════════════════════════════════════════════════════════
# V2 推送预览 / 历史重放（与引擎推送同一渲染路径，所见即所得）
# ═══════════════════════════════════════════════════════════════════════

@ttl_cache(TTL_ALERTS)
def quotes_snapshot(codes: tuple[str, ...]) -> dict:
    """tencent_quote 的 5s 缓存薄包装（规则表实时价 / 推送预览用）。

    引擎 tick 每 5s 直连 tencent_quote；路由侧高频轮询（前端 5s 一拉）
    经此包装与上游节流对齐，不再成倍打腾讯。codes 用 tuple 使其可哈希。
    """
    return astock.tencent_quote(list(codes))


def _sound_of(items: list[dict], settings: dict) -> str | None:
    """组内含 break → sound_break，否则 sound_touch；空串统一转 None（不传参）。"""
    has_break = any(e["direction"] == "break_below" for e in items)
    return (settings.get("sound_break") if has_break else settings.get("sound_touch")) or None


def _has_position_risk(items: list[dict]) -> bool:
    """真正的持仓风险动作（减仓/卖出）不应被普通提醒的防骚扰预算压掉。"""
    return any(
        e.get("role") == "holding"
        and str(e.get("action_kind") or "") in ("sell", "reduce")
        for e in items
    )


def _preview_next_line(code: str, direction: str, level: float,
                       trade_date: str, extra: list[tuple[str, float]]) -> tuple[str, float] | None:
    """预览版"距下一线"：候选 = 该股当日 armed/watching 价格线 + 其余预览项的线。

    与 _next_line_of 同语义（方向侧最近、同价剔除），但不依赖规则行 id——
    预览项没有入库，extra 由调用方把其余预览项的 (label, level) 传进来补候选。
    """
    want_above = direction == "cross_above"
    candidates: list[tuple[str, float]] = []
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT line, direction, price_level FROM alert_rules"
            " WHERE trade_date=? AND code=? AND status IN ('armed','watching')"
            " AND line!='pct' AND price_level>0",
            (trade_date, code)).fetchall()
    for r in rows:
        candidates.append((_line_display(dict(r)), float(r["price_level"])))
    candidates.extend(extra)
    beyond = [(lb, lv) for lb, lv in candidates if lv != level and (lv > level) == want_above]
    if not beyond:
        return None
    return (min if want_above else max)(beyond, key=lambda c: c[1])


def build_push_preview(user_id: int, code: str, items: list[dict], *,
                       name: str = "", use_live: bool = True,
                       quote_fn=None, now: datetime | None = None) -> dict:
    """构造与引擎 _fire→_push_one 同构的预览推送（不发送、不落库）。

    items 每项：{line, direction, price_level, tolerance?, note?, fired_price?}。
    - use_live → 拉实时行情填充 fired_price/change_pct/vol_ratio/limit_flag/名称；
      显式给了 fired_price 的项优先用之（改价位能预览"若在此价触发"的样子）；
    - 行情不可用且未给 fired_price → 以线位代替现价（保证模板可见，正文
      数据段按缺省省略，与引擎缺数据行为一致）；
    - seq_of_day = 当日该股已确认事件数 + 1（与 _fire 同口径）。
    """
    code = astock.normalize_code(code or "")
    if len(code) != 6:
        raise RuleError("股票代码应为 6 位数字")
    if not items:
        raise RuleError("预览至少需要一条线")
    init_db()  # _preview_next_line/_seq_of_day 查库，纯新库也要能直接预览
    moment = _localize(now) if now is not None else datetime.now(SHANGHAI)
    trade_date = moment.date().isoformat()
    availability = portfolio.holding_availability(
        user_id, trade_date, (code,)).get(code) or {}
    role = "holding" if availability else None
    live = None
    live_meta = None
    if use_live:
        fetch = quote_fn or quotes_snapshot
        quotes = fetch((code,))
        live = quotes.get(code) if isinstance(quotes, dict) else None
        if isinstance(live, dict) and live.get("price"):
            live_meta = {
                "price": float(live["price"]),
                "change_pct": _num(live.get("change_pct")),
                "vol_ratio": _num(live.get("vol_ratio")),
            }
    evts: list[dict] = []
    for idx, item in enumerate(items):
        line = str(item.get("line") or "custom")
        direction = str(item.get("direction") or "break_below")
        level = _as_float(item.get("price_level"))
        if level is None or level <= 0:
            raise RuleError(f"第 {idx + 1} 条线 price_level 必须大于 0")
        price = _as_float(item.get("fired_price"))
        if price is None or price <= 0:
            price = live_meta["price"] if live_meta else level
        quote_ctx = live if (price == (live_meta or {}).get("price")) else None
        extra = [(("自设提醒价" if i.get("line") in ("custom", None) else _LINE_DISPLAY.get(
            str(i.get("line")), "自设提醒价")), float(i["price_level"]))
            for i in items if i is not item and _as_float(i.get("price_level"))]
        next_info = (None if line == "pct" else
                     _preview_next_line(code, direction, level, trade_date, extra))
        next_level = next_info[1] if next_info else None
        evts.append({
            "user_id": user_id, "code": code,
            "name": name or (live.get("name") if isinstance(live, dict) else "") or code,
            "line": line,
            "direction": direction,
            "label": _line_display({"line": line, "direction": direction}),
            "level": level, "price": price,
            "change_pct": _num(quote_ctx.get("change_pct")) if isinstance(quote_ctx, dict) else None,
            "vol_ratio": _num(quote_ctx.get("vol_ratio")) if isinstance(quote_ctx, dict) else None,
            "limit_flag": _limit_flag(price, quote_ctx) if quote_ctx is not None else "",
            "seq": _seq_of_day(trade_date, code, user_id) + idx,
            "next_line": next_info[0] if next_info else None,
            "dist_pct": round((next_level - price) / price * 100, 2) if next_level else None,
            "note": str(item.get("note") or ""),
            "role": role,
            "today_buy_shares": _as_float(availability.get("today_buy_shares")) or 0.0,
            "sellable_shares": _as_float(availability.get("sellable_shares")) or 0.0,
            "locked_shares": _as_float(availability.get("locked_shares")) or 0.0,
            "t1_locked": bool(availability.get("t1_locked")),
        })
    settings = alert_settings.get_settings(user_id)
    ordered = sorted(evts, key=_severity_key)
    return {
        "code": code, "name": evts[0]["name"], "merged": len(evts),
        "title": _push_title(evts, settings),
        "body": "\n".join(_push_line(e, settings) for e in ordered),
        "sound": _sound_of(evts, settings),
        "group": "盯盘", "url": bark.stock_url(code),
        "live": live_meta,
    }


def get_event(event_id: int, user_id: int | None = None) -> dict | None:
    """单条触发事件（预览重放 / 前端详情用）。"""
    init_db()
    sql = f"SELECT {_EVENT_COLUMNS} FROM alert_events WHERE id=?"
    params: list = [event_id]
    if user_id is not None:
        sql += " AND user_id=?"
        params.append(user_id)
    with db.get_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def replay_event_push(event: dict) -> dict:
    """历史事件重放：context_json + 规则备注 + **当前**配置渲染当时的推送。

    配置是"现在的"而非"当时的"（未存配置快照）——重放的目的是调模板时
    对照历史事件在新配置下的呈现，这正是所要的语义。规则已删则备注为空。
    """
    try:
        ctx = json.loads(event.get("context_json") or "{}")
    except ValueError:
        ctx = {}
    note = ""
    rule = _get_rule(int(event["rule_id"])) if event.get("rule_id") else None
    if rule is not None and rule.get("user_id") == event.get("user_id"):
        note = rule.get("note") or ""
    evt = {
        "user_id": event["user_id"], "code": event["code"], "name": event["name"],
        "line": event["line"],
        "direction": event["direction"],
        "label": _line_display({"line": event["line"], "direction": event["direction"]}),
        "level": float(event["price_level"]),
        "price": float(event["fired_price"] or event["price_level"]),
        "change_pct": _num(ctx.get("change_pct")), "vol_ratio": _num(ctx.get("vol_ratio")),
        "limit_flag": str(ctx.get("limit_flag") or ""),
        "seq": int(_as_float(ctx.get("seq_of_day")) or 1),
        "next_line": _plain_line_label(ctx.get("next_line")),
        "dist_pct": _num(ctx.get("dist_pct")),
        "note": note,
        "role": ctx.get("role"),
        "today_buy_shares": _num(ctx.get("today_buy_shares")),
        "sellable_shares": _num(ctx.get("sellable_shares")),
        "locked_shares": _num(ctx.get("locked_shares")),
        "t1_locked": bool(ctx.get("t1_locked")),
    }
    settings = alert_settings.get_settings(int(event["user_id"]))
    return {
        "event_id": event["id"], "code": evt["code"],
        "title": _push_title([evt], settings), "body": _push_line(evt, settings),
        "sound": _sound_of([evt], settings), "group": "盯盘",
        "url": bark.stock_url(evt["code"]),
    }


class MonitorEngine:
    """盯盘引擎：状态机 + IO 编排，全部依赖可注入。

    默认依赖指向真实实现（生产 / main.py startup）；测试注入假时钟
    （now_fn）、假 sleep、mock 行情与同步即可离线驱动全状态机。
    """

    def __init__(self, *, now_fn=None, quote_fn=None, intraday_fn=None,
                 sleep_fn=None, sync_fn=None, push_fn=None, settings_fn=None):
        self._now_fn = now_fn or (lambda: datetime.now(SHANGHAI))
        self._quote_fn = quote_fn or astock.tencent_quote
        self._intraday_fn = intraday_fn or astock.tencent_intraday_detail
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._sync_fn = sync_fn or sync_journal_rules
        # 推送出口：签名同 bark.send_bark(title, body, *, sound, url, ...) -> bool
        self._push_fn = push_fn or bark.send_bark
        # 推送配置出口（V2）：按 user_id 取 alert_settings；注入假实现可离线测配置联动
        self._settings_fn = settings_fn or alert_settings.get_settings
        self._last_minute: str | None = None   # 分钟号变化才做 watching 复核
        self._synced_date: str | None = None   # 当日已同步过 journal 则跳过（幂等）
        self._manual_members_synced_date: str | None = None
        self._manual_cloned_date: str | None = None  # 当日已重挂 manual 规则（幂等）
        self._holding_synced_date: str | None = None  # 当日已对齐持仓自动规则
        self._pending: list[dict] = []         # 本 tick 触发、待推送的事件（tick 末合并发）

    # ── 主循环 ──────────────────────────────────────────────────────────
    async def run(self, max_ticks: int | None = None) -> None:
        """常驻运行；max_ticks 仅供测试限定迭代次数。

        单次迭代的任何异常（行情失败/单条规则炸掉）记日志后继续下一 tick，
        绝不让循环崩溃；CancelledError（shutdown cancel）原样上抛保证干净退出。
        """
        logger.info("盯盘引擎启动（tick=%gs）", TICK_INTERVAL)
        ticks = 0
        try:
            while max_ticks is None or ticks < max_ticks:
                try:
                    delay = await self._iteration()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("盯盘 tick #%d 异常，跳过本 tick", ticks + 1)
                    delay = TICK_INTERVAL
                ticks += 1
                if max_ticks is not None and ticks >= max_ticks:
                    break
                await self._sleep_fn(delay)
        except asyncio.CancelledError:
            logger.info("盯盘引擎收到取消信号，退出")
            raise
        logger.info("盯盘引擎本次运行结束（%d ticks）", ticks)

    async def _iteration(self) -> float:
        """一个评估周期，返回距下次唤醒的秒数。"""
        now = _localize(self._now_fn())
        # 15:00 前的每个交易日迭代都保证当日 journal 已同步（幂等）：
        # 覆盖 08:55 定点、进程盘中重启（当日规则已生成则跳过、保留 fired
        # 状态）、凌晨重启三种时序；15:00 后既不评估也不同步（当日 journal
        # 15:10 才落盘，收盘后同步会覆写已评估完的当日规则）。
        if now.weekday() < 5 and now.time() < SESSION_END:
            await self._ensure_manual_members(now)
            await self._ensure_synced(now)
            await self._ensure_holding_rules(now)
            await self._maybe_auction(now)
        if not is_trading_now(now):
            return self._seconds_until_wake(now)
        await self._evaluate(now)
        return TICK_INTERVAL

    # ── 同步桥 ──────────────────────────────────────────────────────────
    async def _maybe_auction(self, now: datetime) -> None:
        """在 09:20/09:25 推送完整 journal + holding 股票计划摘要。

        成员来自 alert_plan_sources，不依赖规则是否 fired/paused；无买卖点、
        无线位或行情缺失也照常发送。汇总不写 alert_events、不改规则状态。
        """
        slot = auction_alert_slot(now)
        if slot is None or not bark.is_alerts_push_enabled():
            return
        trade_date = now.date().isoformat()
        owner_id = bark.get_owner_user_id()
        user_ids = [uid for uid in get_plan_user_ids(trade_date) if owner_id is None or uid == owner_id]
        codes = get_plan_codes(trade_date)
        if not user_ids or not codes:
            return
        try:
            quotes = await asyncio.to_thread(self._quote_fn, codes)
        except Exception:
            logger.exception("竞价提醒：%s 行情拉取异常，跳过 %s", trade_date, slot)
            quotes = {}
        fresh = {
            code: quote for code, quote in quotes.items()
            if not is_stale_quote(quote, trade_date)
        }
        for user_id in user_ids:
            plans = build_stock_plans(
                trade_date, user_id, quotes=fresh, now=now)
            plans = [
                plan for plan in plans
                if not is_plan_muted(user_id, trade_date, plan["code"])
            ]
            if not plans:
                continue
            digest = build_plan_auction_digest(plans, slot)
            cfg = self._settings_fn(user_id)
            sound = cfg.get("sound_touch") or None
            digest_id = await asyncio.to_thread(
                claim_auction_digest,
                user_id, trade_date, slot, digest["title"], digest["body"])
            if digest_id is None:
                continue
            try:
                delivered = await asyncio.to_thread(
                    self._push_fn, digest["title"], digest["body"], sound=sound)
            except Exception:
                await asyncio.to_thread(complete_auction_digest, digest_id, False)
                logger.exception("竞价提醒：%s %s 推送异常", trade_date, slot)
                continue
            await asyncio.to_thread(
                complete_auction_digest, digest_id, bool(delivered))
            if delivered:
                logger.info(
                    "竞价提醒：%s %s 已送达 user=%s，股票 %d 只，缺行情 %d 只",
                    trade_date, slot, user_id, digest["stocks"], digest["missing"])
            else:
                logger.warning(
                    "竞价提醒：%s %s 推送失败 user=%s，股票 %d 只",
                    trade_date, slot, user_id, digest["stocks"])

    async def _ensure_synced(self, now: datetime) -> None:
        trade_date = now.date().isoformat()
        # manual 规则跨日重挂与 journal 同步是两件事，分开判定：journal 有
        # "当日已生成则跳过"的重启守卫（保住 fired 状态），重挂不受其影响——
        # 盘中重启时今日 manual 规则可能尚未克隆，必须照常补上。
        await self._clone_manual_rules(trade_date)
        if self._synced_date == trade_date:
            return
        if journal_rules_generated(trade_date):
            # 盘中/凌晨重启：当日 journal 规则已在库里（可能已带 fired/watching
            # 状态）。全量替换会把 fired 重置成 armed → 同一规则当日二次触发、
            # 重复事件，违反"fired 当日不重挂"。故规则已生成就绝不重建
            # （design.md：仅"到 08:55 且当日 journal 规则未生成"才同步）。
            self._synced_date = trade_date
            return
        try:
            result = await asyncio.to_thread(self._sync_fn, trade_date)
        except Exception:
            # 同步失败不阻断盯盘（manual 规则仍生效），当日不反复重试刷日志
            logger.exception("盯盘同步异常：%s 当日仅尝试这一次", trade_date)
            self._synced_date = trade_date
            return
        self._synced_date = trade_date
        if result.get("ok"):
            logger.info("盯盘引擎：%s journal 同步完成（%s）", trade_date, result)
        else:
            # journal 缺失/观察池空：sync_journal_rules 已记 WARNING，这里点明引擎侧后果
            logger.warning("盯盘引擎：%s journal 同步未产出规则（%s），今日仅手动/持仓规则生效",
                           trade_date, result)

    async def _ensure_manual_members(self, now: datetime) -> None:
        """Project persistent manual stocks once per day without resetting state."""
        trade_date = now.date().isoformat()
        if self._manual_members_synced_date == trade_date:
            return
        if manual_members_generated(trade_date):
            self._manual_members_synced_date = trade_date
            return
        try:
            result = await asyncio.to_thread(sync_manual_members, trade_date)
            logger.info("盯盘引擎：%s 手动股票同步完成（%s）", trade_date, result)
        except Exception:
            logger.exception("盯盘手动股票同步异常：%s 当日仅尝试这一次", trade_date)
        self._manual_members_synced_date = trade_date

    async def _ensure_holding_rules(self, now: datetime) -> None:
        """每日把当前持仓对账进盯盘；失败不阻断 journal/manual 规则。"""
        trade_date = now.date().isoformat()
        if self._holding_synced_date == trade_date:
            return
        try:
            result = await asyncio.to_thread(sync_holding_rules, trade_date)
            logger.info("盯盘引擎：%s 持仓同步完成（%s）", trade_date, result)
        except Exception:
            logger.exception("盯盘持仓同步异常：%s 当日仅尝试这一次", trade_date)
        self._holding_synced_date = trade_date

    async def _clone_manual_rules(self, trade_date: str) -> None:
        """每日一次：最近更早交易日的非 paused manual 规则克隆为今日 armed，
        随后对 auto_level=1 的线型规则按最新日K重算 price_level（M5）。

        克隆是纯 DB，重算要拉日K（每 code 一次网络调用），整体丢线程池
        （to_thread）不阻塞事件循环；两者失败都不阻断盯盘、当日不重试，
        clone_manual_rules / recalc_auto_levels 各自幂等，进程重启后重复
        调用无副作用。
        """
        if self._manual_cloned_date == trade_date:
            return
        try:
            await asyncio.to_thread(clone_manual_rules, trade_date)
        except Exception:
            logger.exception("盯盘重挂异常：%s 当日仅尝试这一次", trade_date)
        try:
            await asyncio.to_thread(recalc_auto_levels, trade_date)
        except Exception:
            logger.exception("自动线位重算异常：%s 当日仅尝试这一次（规则保留旧线位）",
                             trade_date)
        self._manual_cloned_date = trade_date

    # ── 休眠调度 ────────────────────────────────────────────────────────
    def _seconds_until_wake(self, now: datetime) -> float:
        """非交易时段睡到最近的关注点：当日 08:55、竞价节点、09:30、13:00 或次日 08:55。

        不空转：竞价、午休、收盘后、周末一律一次长睡到点（08:55 醒来先同步）。
        """
        candidates = []
        if now.weekday() < 5:
            wake_times = (SYNC_AT, *(at for at, _ in AUCTION_ALERT_SLOTS),
                          time(9, 30), time(13, 0))
            for at in wake_times:
                wake = datetime.combine(now.date(), at, tzinfo=SHANGHAI)
                if wake > now:
                    candidates.append(wake)
        next_day = now.date()
        while True:
            next_day += timedelta(days=1)
            if next_day.weekday() < 5:
                break
        candidates.append(datetime.combine(next_day, SYNC_AT, tzinfo=SHANGHAI))
        wake = min(candidates)
        delay = max((wake - now).total_seconds(), 1.0)
        logger.info("盯盘休眠：非评估时段，%.0f 秒后于 %s 唤醒", delay, wake.isoformat())
        return delay

    # ── 评估与状态机 ────────────────────────────────────────────────────
    async def _evaluate(self, now: datetime) -> None:
        trade_date = now.date().isoformat()
        rules = get_active_rules(trade_date)
        if not rules:
            return
        codes = sorted({r["code"] for r in rules})
        quotes = await asyncio.to_thread(self._quote_fn, codes)
        if not quotes:
            logger.warning("盯盘 tick：%s 行情拉取为空（%d 条规则），本 tick 放弃",
                           trade_date, len(rules))
            return
        # 分钟号在行情成功后才推进：行情失败的 tick 不吞掉分钟边界复核
        minute_key = now.strftime("%H:%M")
        minute_changed = minute_key != self._last_minute
        self._last_minute = minute_key
        recheck = [r for r in rules if r["status"] == "watching"]

        fired = entered = 0
        for rule in rules:
            if rule["status"] != "armed":
                continue
            try:
                quote = quotes.get(rule["code"])
                if is_stale_quote(quote, trade_date):
                    quote = None
                action = evaluate_tick(rule, quote)
                if action == ACTION_FIRE:
                    self._fire(rule, _quote_price(quote), now, quote,
                               quotes=quotes)
                    fired += 1
                elif action == ACTION_WATCH:
                    self._watch(rule, _quote_price(quote), now)
                    entered += 1
            except Exception:
                logger.exception("盯盘规则 #%s 评估异常，跳过该规则", rule.get("id"))

        vetoes = 0
        if minute_changed and recheck:
            fired_more, vetoes = await self._minute_recheck(recheck, now, trade_date, quotes)
            fired += fired_more
        logger.info("盯盘 tick %s %s：规则 %d，fired %d，入带 %d，否决 %d",
                    trade_date, minute_key, len(rules), fired, entered, vetoes)
        # tick 末统一推送：同 tick 同股的 armed 命中与分钟确认合并为一条
        if self._pending:
            await self._dispatch_pushes(now, trade_date)

    async def _minute_recheck(self, watching: list[dict], now: datetime,
                              trade_date: str, quotes: dict) -> tuple[int, int]:
        """watching 复核：按 code 去重拉当日分时，逐规则用已完成 bar 裁决。"""
        by_code: dict[str, list[dict]] = {}
        for rule in watching:
            by_code.setdefault(rule["code"], []).append(rule)
        all_rules = get_rules(trade_date)
        fired = vetoed = 0
        for code, group in sorted(by_code.items()):
            try:
                detail = await asyncio.to_thread(self._intraday_fn, code)
            except Exception:
                logger.exception("盯盘分钟复核：%s 分时拉取失败，保持 watching", code)
                continue
            points = detail.get("points") if isinstance(detail, dict) else None
            if not isinstance(detail, dict) or detail.get("date") != trade_date or not points:
                logger.warning("盯盘分钟复核：%s 无当日分时数据，保持 watching", code)
                continue
            for rule in group:
                try:
                    context = dict(rule)
                    siblings = [
                        r for r in all_rules
                        if r["code"] == code and r["user_id"] == rule["user_id"]
                        and r["source"] == rule["source"]
                    ]
                    for sibling in siblings:
                        if sibling["line"] == "s2":
                            context["s2"] = float(sibling["price_level"])
                        elif (sibling["line"] == "buy_zone"
                              and sibling["direction"] == "cross_above"):
                            context["buy_hi"] = float(sibling["price_level"])
                    state = minute_confirmation_state(context, points, now)
                    with db.get_conn() as conn:
                        conn.execute(
                            "UPDATE alert_rules SET confirmed_bars=? WHERE id=?",
                            (int(state.get("confirmed_bars") or 0), rule["id"]))
                    action = state["action"]
                    if action == ACTION_CONFIRM:
                        bars = state.get("bars") or []
                        bar = bars[-1] if bars else {}
                        self._fire(context, _as_float(bar.get("price")), now,
                                   quotes.get(code), quotes=quotes)
                        fired += 1
                    elif action == ACTION_LEAVE:
                        self._veto(rule, latest_completed_bar(points, now) or {},
                                   now, quotes.get(code))
                        vetoed += 1
                except Exception:
                    logger.exception("盯盘规则 #%s 分钟复核异常，跳过", rule.get("id"))
        return fired, vetoed

    # ── 状态迁移落库（引擎是 alert 两表的唯一写者）───────────────────────
    def _watch(self, rule: dict, price: float | None, now: datetime) -> None:
        watched_at = _localize(now).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE alert_rules"
                " SET status='watching', watching_at=COALESCE(watching_at, ?),"
                " confirmed_bars=0 WHERE id=?",
                (watched_at, rule["id"]))
        logger.info("盯盘入带：%s %s %s 现价 %s 进入带宽（线位 %.3f），转 watching",
                    rule["code"], rule["name"], rule["line"],
                    f"{price:.3f}" if price else "?", rule["price_level"])

    def _fire(self, rule: dict, price: float | None, now: datetime, quote,
              *, quotes: dict | None = None) -> None:
        if price is None or price <= 0:
            return
        fired_at = _localize(now).isoformat(timespec="seconds")
        notify = bool(int(rule.get("notify", 1)))
        seq = _seq_of_day(rule["trade_date"], rule["code"], rule["user_id"])
        # 推送模板字段：同股下一根更远的未触发线 + 现价距该线百分比
        # （查询须发生在本规则置 fired 之前，否则自己会被排除逻辑误伤——
        #   实现里本就按 id!=当前规则 排除，先后皆可，但语义上先取更直白；
        #   pct 线阈值与价位不可比，不参与下一线）
        next_info = None if rule["line"] == "pct" else _next_line_of(rule)
        next_line = next_info[0] if next_info else None
        next_level = next_info[1] if next_info else None
        dist_pct = round((next_level - price) / price * 100, 2) if next_level else None
        plan_role = (
            "holding" if rule.get("source") == "holding"
            else "journal" if rule.get("source") == "journal"
            or int(rule.get("plan_managed") or 0) == 1
            else "manual"
        )
        availability: dict = {}
        if plan_role == "holding":
            try:
                availability = portfolio.holding_availability(
                    int(rule["user_id"]), rule["trade_date"],
                    (rule["code"],),
                ).get(rule["code"]) or {}
            except Exception:
                logger.exception(
                    "盯盘触发：%s 持仓可卖数量计算失败，推送不附 T+1 数量",
                    rule["code"])
        sellable_shares = _as_float(availability.get("sellable_shares")) or 0.0
        locked_shares = _as_float(availability.get("locked_shares")) or 0.0
        t1_locked = bool(availability.get("t1_locked")) or locked_shares > 0
        position_context = {
            "today_buy_shares": _as_float(availability.get("today_buy_shares")) or 0.0,
            "sellable_shares": sellable_shares,
            "locked_shares": locked_shares,
            "t1_locked": t1_locked,
        } if plan_role == "holding" and availability else {}
        action_kind = plan_action_kind(
            plan_role, rule["line"], rule["direction"])
        action_key = ":".join((
            rule["trade_date"], str(rule["user_id"]), rule["code"],
            action_kind, str(rule["id"]), "1",
        ))
        # 当日计划静音是按股的总开关：覆盖全部来源（含自设规则），
        # 静音后事件照常落库但 delivery_status=muted，_push_one 不再外呼
        muted = is_plan_muted(int(rule["user_id"]), rule["trade_date"], rule["code"])
        context = {
            "change_pct": _num(quote.get("change_pct")) if isinstance(quote, dict) else None,
            "vol_ratio": _num(quote.get("vol_ratio")) if isinstance(quote, dict) else None,
            "limit_flag": _limit_flag(price, quote),
            "seq_of_day": seq,
            "next_line": next_line,
            "dist_pct": dist_pct,
            "role": plan_role,
            "action_kind": action_kind,
            "action_key": action_key,
            "cycle_no": 1,
            **position_context,
            "reference": (
                {"low": float(rule["price_level"]),
                 "high": _as_float(rule.get("buy_hi")) or float(rule["price_level"])}
                if action_kind in ("open", "add")
                else {"price": float(rule["price_level"])}
            ),
            "delivery_status": "muted" if muted else "pending",
        }
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE alert_rules SET status='fired', fired_at=?, fired_price=?,"
                " watching_at=NULL, confirmed_bars=? WHERE id=?",
                (fired_at, price, int(rule.get("confirm_bars") or 1), rule["id"]))
            if not notify:
                return
            cur = conn.execute(
                """INSERT INTO alert_events (
                       rule_id, user_id, code, name, trade_date, line, direction,
                       price_level, fired_price, fired_at, context_json,
                       channel, delivered, confirmed)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?, 'bark', 0, 1)""",
                (rule["id"], rule["user_id"], rule["code"], rule["name"],
                 rule["trade_date"], rule["line"], rule["direction"],
                 rule["price_level"], price, fired_at, json.dumps(context, ensure_ascii=False)))
            event_id = int(cur.lastrowid)
        # 事件先落库（delivered=0），推送在 tick 末统一决策——失败不丢事件；
        # user_id/note 随事件带出，供推送时按用户取配置与渲染"备注"段
        self._pending.append({
            "event_id": event_id, "user_id": rule["user_id"],
            "code": rule["code"], "name": rule["name"],
            "line": rule["line"],
            "direction": rule["direction"], "label": _line_display(rule),
            "level": float(rule["price_level"]), "price": float(price),
            "change_pct": context["change_pct"], "vol_ratio": context["vol_ratio"],
            "limit_flag": context["limit_flag"], "seq": seq,
            "next_line": next_line, "dist_pct": dist_pct,
            "note": rule.get("note") or "",
            "role": plan_role,
            "action_kind": action_kind,
            "action_key": action_key,
            **position_context,
        })
        logger.info("盯盘触发：%s %s %s 现价 %.3f（今日第 %d 次）%s",
                    rule["code"], rule["name"], rule["line"], price, seq,
                    context["limit_flag"] or "")

    def _veto(self, rule: dict, bar: dict, now: datetime, quote) -> None:
        """长针否决：分钟收盘离开带宽，回 armed 并记 confirmed=0（仅记档不推送）。"""
        fired_at = _localize(now).isoformat(timespec="seconds")
        close = _as_float(bar.get("price"))
        notify = bool(int(rule.get("notify", 1)))
        context = {
            "change_pct": _num(quote.get("change_pct")) if isinstance(quote, dict) else None,
            "vol_ratio": _num(quote.get("vol_ratio")) if isinstance(quote, dict) else None,
            "bar_time": bar.get("time"),
            "reason": "minute_veto",
        }
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE alert_rules SET status='armed', watching_at=NULL,"
                " confirmed_bars=0 WHERE id=?", (rule["id"],))
            if notify:
                conn.execute(
                    """INSERT INTO alert_events (
                           rule_id, user_id, code, name, trade_date, line, direction,
                           price_level, fired_price, fired_at, context_json,
                           channel, delivered, confirmed)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?, 'bark', 0, 0)""",
                    (rule["id"], rule["user_id"], rule["code"], rule["name"],
                     rule["trade_date"], rule["line"], rule["direction"],
                     rule["price_level"], close, fired_at,
                     json.dumps(context, ensure_ascii=False)))
        logger.info("盯盘否决：%s %s %s %s 分钟收盘 %s 离开带宽，回 armed（confirmed=0）",
                    rule["code"], rule["name"], rule["line"], bar.get("time"),
                    f"{close:.3f}" if close else "?")

    # ── 推送（M3 + V2 配置化）：合并 → 配置/防骚扰决策 → to_thread 外呼 → 回写 delivered ──
    async def _dispatch_pushes(self, now: datetime, trade_date: str) -> None:
        """tick 末统一推送：本 tick 触发的事件按股分组，同股合并成一条消息。

        防骚扰预算（PRD R4 + V2 可配置）：单股当日已推送达上限、或距上次推送
        不足冷却秒数 → 本批事件仅落库（delivered=0 不推送）；持仓的减仓/
        卖出提醒例外，始终尝试外呼。min_severity=break_only 时非破位组不
        推送。单股推送异常只损失该股本 tick 的推送，不影响其他股票与主循环
        （事件已在库，不丢）。
        """
        pending, self._pending = self._pending, []
        by_user_code: dict[tuple[int, str], list[dict]] = {}
        for evt in pending:
            key = (int(evt.get("user_id") or 1), evt["code"])
            by_user_code.setdefault(key, []).append(evt)
        for (user_id, code), items in sorted(by_user_code.items()):
            try:
                settings = self._settings_fn(user_id)
                await self._push_one(code, items, now, trade_date, settings)
            except Exception:
                logger.exception("盯盘推送：user=%s %s 推送编排异常，事件保留 delivered=0",
                                 user_id, code)

    async def _push_one(self, code: str, items: list[dict], now: datetime,
                        trade_date: str, settings: dict | None = None) -> None:
        user_id = int(items[0].get("user_id") or 1)
        if not bark.is_alerts_push_enabled():
            logger.debug("盯盘推送已在后台关闭：%s 仅落库不外呼", code)
            return
        owner_id = bark.get_owner_user_id()
        if owner_id is not None and user_id != owner_id:
            logger.info("盯盘推送：user=%s 非绑定归属账号（%s），跳过外呼", user_id, owner_id)
            return
        if is_plan_muted(user_id, trade_date, code):
            # 当日静音 = 该股全部推送关闭（自设/持仓/观察池一视同仁）：
            # 事件仅落库并标记 muted，不外呼 bark
            with db.get_conn() as conn:
                for item in items:
                    row = conn.execute(
                        "SELECT context_json FROM alert_events WHERE id=?",
                        (item["event_id"],)).fetchone()
                    try:
                        context = json.loads((row["context_json"] if row else "") or "{}")
                    except ValueError:
                        context = {}
                    context["delivery_status"] = "muted"
                    conn.execute(
                        "UPDATE alert_events SET context_json=? WHERE id=?",
                        (json.dumps(context, ensure_ascii=False), item["event_id"]))
            logger.info("盯盘推送：user=%s %s 今日已静音，%d 条事件仅落库不推送",
                        user_id, code, len(items))
            return
        cfg = settings or alert_settings.DEFAULT_SETTINGS
        if (cfg.get("min_severity") == "break_only"
                and not any(e["direction"] == "break_below" for e in items)):
            logger.info("盯盘推送：%s 非破位类事件被 min_severity=break_only 过滤，仅落库", code)
            return
        cooldown = float(cfg.get("push_cooldown", PUSH_COOLDOWN_SECONDS))
        pushed, last_at = _push_stats(
            trade_date, code, int(items[0].get("user_id") or 1))
        position_risk = _has_position_risk(items)
        if pushed >= int(cfg.get("push_daily_cap", PUSH_DAILY_CAP)):
            if not position_risk:
                logger.info("盯盘推送：%s 今日已推送 %d 条达上限，仅落库", code, pushed)
                return
            logger.info("盯盘推送：%s 今日已推送 %d 条达上限，减仓/卖出提醒仍推送",
                        code, pushed)
        if last_at is not None and (now - last_at).total_seconds() < cooldown:
            if not position_risk:
                logger.info("盯盘推送：%s 距上次推送 %.0fs（%.0fs 冷却期内），仅落库 delivered=0",
                            code, (now - last_at).total_seconds(), cooldown)
                return
            logger.info("盯盘推送：%s 距上次推送 %.0fs（%.0fs 冷却期内），减仓/卖出提醒仍推送",
                        code, (now - last_at).total_seconds(), cooldown)
        title = _push_title(items, cfg)
        body = "\n".join(_push_line(e, cfg) for e in sorted(items, key=_severity_key))
        has_break = any(e["direction"] == "break_below" for e in items)
        sound = (cfg.get("sound_break") if has_break else cfg.get("sound_touch")) or None
        url = bark.stock_url(code)  # APP_BASE_URL 未配置 → 空串（推送不带跳转）
        # 推送是阻塞 IO，丢线程池（沿用行情/分时的 to_thread 模式）
        try:
            ok = await asyncio.to_thread(self._push_fn, title, body, sound=sound, url=url)
        except Exception:
            logger.exception("盯盘推送：%s 推送调用异常，事件保留 delivered=0", code)
            return
        if not ok:
            logger.warning("盯盘推送：%s 推送失败（重试后仍败），事件保留 delivered=0", code)
            return
        with db.get_conn() as conn:
            conn.executemany("UPDATE alert_events SET delivered=1 WHERE id=?",
                             [(e["event_id"],) for e in items])
        logger.info("盯盘推送：%s 已送达（合并 %d 条事件）", code, len(items))


# ── 进程内常驻任务的挂载/卸载（main.py startup/shutdown 调用）───────────

_monitor_task: asyncio.Task | None = None


def _ensure_log_handler() -> None:
    """uvicorn 默认不给 root 配 handler（WARNING+ 才走 lastResort），
    引擎的 INFO 运行日志（启动/同步/触发/休眠）自带 StreamHandler 才可见。"""
    lg = logging.getLogger(__name__)
    if not lg.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        lg.addHandler(handler)
        lg.setLevel(logging.INFO)


async def monitor_loop() -> None:
    """生产常驻入口（main.py startup 挂载；测试请直接构造 MonitorEngine 注入依赖）。"""
    await MonitorEngine().run()


def start_monitor() -> asyncio.Task:
    """startup：拉起引擎任务（幂等，已在跑则原样返回）。"""
    global _monitor_task
    if _monitor_task is None or _monitor_task.done():
        _ensure_log_handler()
        _monitor_task = asyncio.create_task(monitor_loop())
        _monitor_task.add_done_callback(_log_task_exit)
    return _monitor_task


def _log_task_exit(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("盯盘引擎异常退出：%s", exc, exc_info=exc)


async def stop_monitor() -> None:
    """shutdown：cancel 并等待引擎退出，保证进程干净退出。"""
    global _monitor_task
    task, _monitor_task = _monitor_task, None
    if task is None or task.done():
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
