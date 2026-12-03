"""Unified read projection and acknowledgements for the alerts command board."""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from services import alerts, db

SHANGHAI = ZoneInfo("Asia/Shanghai")

POOL_IDS = ("holding", "buy", "wait", "avoid", "data_pending")
ACTION_LABEL = {
    "open": "第一批买点",
    "add": "第一批加仓",
    "reduce": "减仓提醒",
    "sell": "最后防线提醒",
    "avoid": "今天别碰",
    "custom": "自设提醒",
}
ACTION_PRIORITY = {
    "sell": 0, "reduce": 1, "avoid": 2, "open": 3, "add": 3, "custom": 4,
}

GUIDE_TOLERANCE = alerts.DEFAULT_TOLERANCE


def _price_text(value: float | None) -> str:
    return f"{value:.2f}" if value is not None else "关键价"


def _same_line(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return False
    return abs(left - right) <= max(left * GUIDE_TOLERANCE, 0.011)


def _watch_buy_lines(levels: dict) -> tuple[float | None, float | None, float | None]:
    """(第一买点, 最低容忍位, 跌破不参与价)，只用于看板展示。

    风险优先：买入区间倒挂或下沿不高于 S2 时不把下沿当买点；S1 明显低于
    买入区间下沿时只当“最低容忍位”。两者都不可执行时，页面只保留 S2
    这一条“今天别碰”线，不再制造虚假的第一买点。
    """
    s1 = alerts._as_float(levels.get("s1"))
    s2 = alerts._as_float(levels.get("s2"))
    ma5 = alerts._as_float(levels.get("ma5"))
    buy_lo = alerts._as_float(levels.get("buy_lo"))
    buy_hi = alerts._as_float(levels.get("buy_hi"))
    if buy_lo is not None and buy_hi is not None and buy_lo > buy_hi:
        buy_lo = None
        buy_hi = None
    clean = dict(levels)
    if buy_lo is None:
        clean.pop("buy_lo", None)
        clean.pop("buy_hi", None)
    allowed = alerts._buy_line_allowed(clean)
    deep = s1 if allowed["s1_deep"] else None
    if allowed["buy_zone"] and buy_lo is not None:
        trigger = buy_lo
    elif allowed["s1"] and s1 is not None:
        trigger = s1
    else:
        trigger = s2
    invalidation = (
        s2 if s2 is not None
        else deep if deep is not None
        else s1 if s1 is not None
        else ma5
    )
    return trigger, deep, invalidation


def _holding_risk_lines(levels: dict) -> tuple[float | None, float | None]:
    """(第一条风险线, 最后一道线)。

    最后一道线固定取 S2；MA5 只有高于 S2 时才作为更早的减仓提醒。
    S2 在 MA5 上方时隐藏 MA5，避免页面出现“先卖后减”的倒序。
    """
    s1 = alerts._as_float(levels.get("s1"))
    s2 = alerts._as_float(levels.get("s2"))
    ma5 = alerts._as_float(levels.get("ma5"))
    stop = s2 if s2 is not None else (s1 if s1 is not None else ma5)
    warning = (
        ma5
        if ma5 is not None and stop is not None
        and ma5 > stop * (1 + GUIDE_TOLERANCE)
        else None
    )
    return warning, stop


def _guide(
    state: str,
    title: str,
    reason: str,
    action: str,
    invalidation: str,
    trigger: float | None,
    stop: float | None,
    single_line: bool,
    tone: str,
    gap_limit: float | None,
) -> dict:
    return {
        "state": state,
        "title": title,
        "reason": reason,
        "action": action,
        "invalidation": invalidation,
        "trigger_price": round(trigger, 2) if trigger is not None else None,
        "invalidation_price": round(stop, 2) if stop is not None else None,
        "single_line": single_line,
        "tone": tone,
        "gap_limit": gap_limit,
    }


def action_guide(plan: dict) -> dict:
    """把股票计划翻译成一个动作 + 一个到价 + 一个放弃价。

    纯展示层：不改变规则触发。持仓的 S2 是最后一道线，MA5 仅在高于 S2 时
    作为提前减仓提醒；观察股把买入区间下沿当第一买点，S1 明显更低时只当
    最低容忍位，避免把深水回踩说成第一买点。
    """
    role = plan.get("role") or "journal"
    category = plan.get("category") or "data_pending"
    price = alerts._as_float(plan.get("price"))
    levels = plan.get("levels") or {}
    gap = None if role == "holding" else alerts._as_float(levels.get("gap_limit"))

    if price is None or category == "data_pending":
        return _guide(
            "data_pending", "先等等，数据没到",
            "行情或关键价位还没准备好", "数据恢复后再看", "",
            None, None, False, "neutral", gap)

    if role == "holding":
        warning, stop = _holding_risk_lines(levels)
        stop_text = _price_text(stop)
        warning_text = _price_text(warning)
        position = plan.get("position") or {}
        sellable = float(position.get("sellable_shares") or 0)
        locked = float(position.get("locked_shares") or 0)
        t1_locked = bool(position.get("t1_locked")) or locked > 0
        all_locked = t1_locked and sellable <= 0
        lock_note = (
            f"；今天可卖 {sellable:g} 股，另有 {locked:g} 股锁定"
            if t1_locked and sellable > 0
            else f"；今天买入的 {locked:g} 股锁定"
            if all_locked else ""
        )
        if category == "sell":
            if all_locked:
                return _guide(
                    "sell", "今天不能卖",
                    f"现价 {price:.2f}，已跌破最后一道线 {stop_text}{lock_note}",
                    "明天开盘按纪律处理，今天不补仓",
                    f"站回 {stop_text} 上方再重新评估",
                    stop, stop, False, "danger", gap)
            return _guide(
                "sell", "按纪律走",
                f"现价 {price:.2f}，已跌破最后一道线 {stop_text}{lock_note}",
                "不补仓；先按纪律退出或显著降低仓位",
                f"站回 {stop_text} 上方再重新评估",
                stop, stop, False, "danger", gap)
        if category == "reduce":
            if all_locked:
                return _guide(
                    "reduce", "今天不能减",
                    f"现价 {price:.2f}，已跌破第一条风险线 {warning_text}{lock_note}",
                    "明天按减仓纪律处理，今天不补仓",
                    f"跌破 {stop_text} 明天优先退出",
                    warning, stop, False, "warning", gap)
            return _guide(
                "reduce", "先减一点",
                f"现价 {price:.2f}，已跌破第一条风险线 {warning_text}{lock_note}",
                f"反弹到 {warning_text} 上方再评估，不补",
                f"跌破 {stop_text} 再走",
                warning, stop, False, "warning", gap)
        if category == "add":
            confirmed = "今日已有确认记录" in str(plan.get("reason") or "")
            return _guide(
                "add" if confirmed else "near",
                "可以加第一批" if confirmed else "接近支撑，先等站稳",
                f"现价 {price:.2f}，已回到支撑附近",
                (
                    f"跌破 {stop_text} 就取消"
                    if confirmed
                    else f"站稳后再加；跌破 {stop_text} 取消"
                ),
                "",
                warning if warning is not None else stop,
                stop, False, "positive", gap)
        if warning is not None:
            action = f"跌破 {warning_text} 先减"
            invalidation = f"跌破 {stop_text} 再走"
            trigger = warning
        else:
            action = f"跌破 {stop_text} 就走"
            invalidation = f"不补仓；站回 {stop_text} 上方再重新评估"
            trigger = stop
        return _guide(
            "hold", "拿着，不用动",
            f"现价 {price:.2f}，在风险线上方{lock_note}",
            action, invalidation, trigger, stop, False, "positive", gap)

    trigger, deep, stop = _watch_buy_lines(levels)
    single_line = _same_line(trigger, stop) and deep is None
    stop_text = _price_text(stop)
    trigger_text = _price_text(trigger)
    coincident = (
        stop is not None
        and any(_same_line(level, stop) for level in (
            alerts._as_float(levels.get("s1")),
            alerts._as_float(levels.get("buy_lo")),
        ) if level is not None)
    )

    def deep_guide() -> dict:
        return _guide(
            "wait", "到最低容忍位了",
            f"现价 {price:.2f}，已到最低容忍位 {_price_text(deep)}",
            "不是第一买点；只有小仓、且整个板块没走弱才考虑",
            f"跌破 {stop_text} 今天不参与" if stop is not None else "跌破就不再参与",
            deep, stop, False, "warning", gap)

    if category == "avoid":
        reason = str(plan.get("reason") or "已经跌破关键线")
        reason = reason.replace("S2", "最后一道线")
        broken = stop is not None and price <= stop * (1 + GUIDE_TOLERANCE)
        if trigger is None:
            action = "等明确信号再看"
        elif broken and trigger > stop * (1 + GUIDE_TOLERANCE):
            action = f"先看能不能站回 {stop_text}，站回后再看 {trigger_text}"
        elif broken:
            action = f"等它重新站回 {trigger_text} 再看"
        elif price > trigger * (1 + GUIDE_TOLERANCE):
            action = f"等它回落到 {trigger_text} 附近再看"
        else:
            action = f"等它重新站回 {trigger_text} 再看"
        return _guide(
            "avoid", "今天别碰", reason,
            action,
            "" if broken or stop is None
            else f"跌破 {stop_text} 今天不参与",
            trigger, stop, single_line, "warning", gap)

    if category == "buy_signal":
        if deep is not None and price <= deep * (1 + GUIDE_TOLERANCE):
            return deep_guide()
        return _guide(
            "buy", "可以买第一批",
            f"已在 {trigger_text} 上方站稳",
            f"跌破 {stop_text} 就取消" if stop is not None else "跌破关键线就取消",
            "", trigger, stop, single_line, "positive", gap)

    if category == "pending_buy":
        if deep is not None and price <= deep * (1 + GUIDE_TOLERANCE):
            return deep_guide()
        return _guide(
            "near", "到价了，先别急",
            f"现价 {price:.2f}，已到 {trigger_text} 附近",
            f"先看 2 分钟能不能站稳 {trigger_text}",
            f"跌破 {stop_text} 今天不参与" if stop is not None else "",
            trigger, stop, single_line, "positive", gap)

    if deep is not None and price <= deep * (1 + GUIDE_TOLERANCE):
        return deep_guide()
    if trigger is None:
        return _guide(
            "wait", "先观察", "今天没有明确买点",
            "等日报线位或手动设置", "", None, stop, False, "neutral", gap)
    if single_line:
        if coincident:
            reason = (
                f"现价 {price:.2f}，买点价和最后一道线都在 {trigger_text}")
        else:
            reason = f"现价 {price:.2f}，今天就看 {trigger_text} 这条线"
        if price > trigger * (1 + GUIDE_TOLERANCE):
            action = f"守住 {trigger_text} 再看，跌破就不碰"
        elif price < trigger * (1 - GUIDE_TOLERANCE):
            action = f"先看能不能收回 {trigger_text}，收不回就不碰"
        else:
            action = (
                f"站上 {trigger_text} 再看，跌破就不碰" if coincident
                else f"站上 {trigger_text} 再看"
            )
    elif price > trigger * (1 + GUIDE_TOLERANCE):
        distance = (price / trigger - 1) * 100
        reason = f"现价 {price:.2f}，离买点还有 {distance:.1f}%"
        action = f"到 {trigger_text} 附近再看"
    elif price < trigger * (1 - GUIDE_TOLERANCE):
        reason = f"现价 {price:.2f}，已低于买点 {trigger_text}"
        action = f"先看能不能收回 {trigger_text}"
    else:
        reason = f"现价 {price:.2f}，就在买点附近"
        action = f"站稳 {trigger_text} 再看"
    return _guide(
        "wait", "先等，不追", reason, action,
        "" if single_line
        else f"跌破 {stop_text} 今天不参与" if stop is not None else "",
        trigger, stop, single_line, "neutral", gap)


def _event_context(event: dict) -> dict:
    try:
        value = json.loads(event.get("context_json") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _event_kind(event: dict) -> str | None:
    context = _event_context(event)
    stored = context.get("action_kind")
    if stored in ACTION_LABEL:
        return str(stored)
    role = context.get("role")
    line = event.get("line")
    direction = event.get("direction")
    if role in ("holding", "journal"):
        kind = alerts.plan_action_kind(role, str(line), str(direction))
        return kind if kind != "custom" else None
    if role == "manual":
        return "custom"
    # Legacy events used the automatic source directly but omitted a role for
    # custom manual rules. Missing roles therefore remain custom reminders.
    if role is None:
        return "custom"
    if role not in ("holding", "journal", "manual"):
        kind = alerts.plan_action_kind(str(role), str(line), str(direction))
        return kind if kind != "custom" else None
    return None


def _delivery_status(event: dict) -> str:
    if int(event.get("delivered") or 0) == 1:
        return "delivered"
    stored = _event_context(event).get("delivery_status")
    if stored == "muted":
        return "muted"
    return "failed"


def _action_key(event: dict, kind: str) -> str:
    stored = _event_context(event).get("action_key")
    if stored:
        return str(stored)
    return ":".join((
        event["trade_date"], str(event["user_id"]), event["code"], kind,
        str(event["rule_id"]), "1",
    ))


def _action_reference(event: dict, kind: str, levels: dict) -> dict | None:
    if kind in ("open", "add"):
        support = (
            alerts._as_float(event.get("price_level"))
            or levels.get("buy_lo") or levels.get("s1")
        )
        upper = levels.get("buy_hi") or support
        return {"low": support, "high": upper}
    if kind in ("sell", "reduce", "avoid", "custom"):
        return {"price": event.get("price_level")}
    return None


def _custom_event_valid(event: dict, quote: dict | None) -> bool:
    """Custom events stay actionable only while their price condition still holds."""
    if not isinstance(quote, dict):
        return False
    direction = event.get("direction")
    level = alerts._as_float(event.get("price_level"))
    if level is None:
        return False
    if event.get("line") == "pct":
        change = alerts._as_float(quote.get("change_pct"))
        if change is None:
            return False
        return change <= -abs(level) if direction == "break_below" else change >= abs(level)
    price = alerts._quote_price(quote)
    if price is None:
        return False
    if direction == "break_below":
        return price <= level
    if direction == "cross_above":
        return price >= level
    if direction == "touch":
        return abs(price - level) <= level * alerts.DEFAULT_TOLERANCE
    return False


def _current_action_key(plan: dict, events: list[dict]) -> str | None:
    expected = {
        "buy_signal": "open",
        "add": "add",
        "reduce": "reduce",
        "sell": "sell",
        "avoid": "avoid",
    }.get(plan.get("category"))
    if expected is None:
        return None
    for event in events:
        kind = _event_kind(event)
        if kind == expected and int(event["rule_id"]) in set(plan.get("rule_ids") or []):
            return _action_key(event, kind)
    return None


def _daily_guidance(plan: dict, events: list[dict]) -> dict:
    """Turn the current plan state into one persistent instruction for today.

    A fired event means the user was reminded, not that the trade was executed.
    The guidance therefore keeps following the live price after a sell/reduce
    reminder and only clears the risk when the stock recovers above the
    corresponding level.
    """
    kinds = {
        kind
        for event in events
        if int(event.get("confirmed") or 0) == 1
        and (kind := _event_kind(event)) is not None
    }
    reminded = [
        ACTION_LABEL[kind] for kind in ("sell", "reduce", "open", "add")
        if kind in kinds
    ]
    category = plan.get("category")
    role = plan.get("role")
    position = plan.get("position") or {}
    sellable = float(position.get("sellable_shares") or 0)
    locked = float(position.get("locked_shares") or 0)
    t1_locked = bool(position.get("t1_locked")) or locked > 0
    all_locked = t1_locked and sellable <= 0

    def out(action: str, headline: str, reason: str, next_step: str,
            tone: str) -> dict:
        return {
            "action": action,
            "headline": headline,
            "reason": reason,
            "next_step": next_step,
            "tone": tone,
            "reminded": reminded,
            "can_sell": role == "holding" and sellable > 0,
            "sellable_shares": sellable if role == "holding" else 0,
            "locked_shares": locked if role == "holding" else 0,
        }

    if category == "data_pending":
        return out(
            "data_pending", "暂不操作", plan.get("reason") or "行情或线位数据不完整",
            "等待数据和价格线恢复后重新计算，不做补仓或卖出判断。", "neutral")

    if role == "holding":
        if category == "sell":
            if all_locked:
                return out(
                    "sell", "今日新买，T+1 锁定",
                    plan.get("reason") or "现价已有效跌破失效位",
                    f"当前 {locked:g} 股为今日买入，今天不能卖出；"
                    "明日按破位纪律处理，期间不补仓。",
                    "danger")
            if "sell" in kinds:
                lock_note = (
                    f"今日可卖 {sellable:g} 股，另有 {locked:g} 股 T+1 锁定。"
                    if t1_locked else ""
                )
                return out(
                    "sell", "卖出提醒已发出，持仓仍在",
                    "现价仍处于失效位下方，提醒已发不等于已经卖出。",
                    lock_note + "继续按退出或显著降仓处理；不再补仓，"
                    "等待价格重新站回关键位。",
                    "danger")
            if t1_locked:
                return out(
                    "sell", f"跌破关键支撑，今日可卖 {sellable:g} 股",
                    f"总持仓 {position.get('shares', 0):g} 股，其中 "
                    f"{locked:g} 股为今日买入，需 T+1 后才能卖出。",
                    f"今日最多卖出 {sellable:g} 股；剩余 {locked:g} 股明日继续"
                    "按破位纪律处理。",
                    "danger")
            return out(
                "sell", "跌破关键支撑，建议卖出",
                plan.get("reason") or "现价已有效跌破失效位",
                "优先降低风险；若决定继续持有，也应把当前价位视为风险区。",
                "danger")

        if category == "reduce":
            if all_locked:
                return out(
                    "reduce", "趋势转弱，今日新买不可减仓",
                    "现价低于趋势线，但当前持仓全部来自今日买入。",
                    f"{locked:g} 股需到下一交易日才能卖出；明日按减仓纪律处理。",
                    "warning")
            if "sell" in kinds:
                lock_note = (
                    f"今日可卖 {sellable:g} 股，另有 {locked:g} 股 T+1 锁定。"
                    if t1_locked else ""
                )
                return out(
                    "reduce", "破位后反抽，优先减仓",
                    "此前已发出卖出提醒，但持仓仍在；当前价格已回到失效位上方，"
                    "却仍未站上趋势线。",
                    lock_note + "利用反抽降低仓位，不急于补回；"
                    "重新站稳趋势线后再评估持有。",
                    "warning")
            headline = "减仓提醒未执行" if "reduce" in kinds else "趋势转弱，建议减仓"
            if t1_locked:
                headline = f"趋势转弱，今日可减 {sellable:g} 股"
            return out(
                "reduce", headline,
                (plan.get("reason") or "现价低于趋势线，但尚未跌破失效位")
                + (f"；另有 {locked:g} 股为今日买入，T+1 锁定" if t1_locked else ""),
                "反弹到趋势线附近优先减仓；重新站稳趋势线前不增加仓位。"
                + (f" 今日买入的 {locked:g} 股明日才能卖出。" if t1_locked else ""),
                "warning")

        if category == "add":
            if "add" in kinds:
                return out(
                    "add", "回踩确认，可按计划加仓",
                    "支撑位已经过分钟确认，原有卖出风险没有继续扩大。",
                    "只有在仓位计划允许时分批加仓；若再次跌破支撑则取消本次加仓思路。",
                    "positive")
            progress = (
                f"当前已完成 {int(plan.get('confirmed_bars') or 0)}/"
                f"{int(plan.get('confirm_bars') or 2)} 根分钟确认。"
            )
            return out(
                "wait", "接近支撑，等待站稳",
                plan.get("reason") or "现价已进入回踩支撑的容差区间",
                progress + "确认后可按计划加仓，未确认前先观察。",
                "positive")

        if category == "hold":
            if t1_locked:
                return out(
                    "hold", "今日新买，T+1 锁定",
                    f"当前持仓 {position.get('shares', 0):g} 股，其中 "
                    f"{locked:g} 股为今日买入；现价尚未触发减仓或退出条件。",
                    f"今天可卖 {sellable:g} 股；锁定股份下一交易日可卖，"
                    "明日再按实时价格更新纪律。",
                    "positive")
            if kinds.intersection({"sell", "reduce"}):
                return out(
                    "hold", "风险暂缓，继续持有",
                    "今天出现过卖出或减仓提醒，但现价已经重新回到趋势线上方。",
                    "暂不追卖，也不追高；再次跌破趋势线或失效位时重新执行风险动作。",
                    "positive")
            return out(
                "hold", "维持持有",
                plan.get("reason") or "现价仍在趋势线和失效位上方",
                "继续观察趋势线；跌破趋势线转减仓，跌破失效位转退出。",
                "positive")

    if category == "avoid":
        return out(
            "avoid", "今天不参与",
            plan.get("reason") or "现价处于失效位下方或高开过大",
            "等待重新回到有效区间并完成支撑确认，不追价、不接下跌中的价格。",
            "neutral")
    if category == "buy_signal":
        return out(
            "buy", "买点已确认",
            plan.get("reason") or "回踩支撑后已完成分钟确认",
            "按仓位计划执行第一批买入；若已经买入，请在持仓中同步实际成交。",
            "positive")
    if category == "pending_buy":
        return out(
            "wait", "到达买点区，等待确认",
            plan.get("reason") or "现价已进入买入区间",
            "等待连续分钟站稳后再买，避免只用一根插针价格成交。",
            "positive")
    return out(
        "wait", "继续等待",
        plan.get("reason") or "当前价格尚未进入有效操作区间",
        "不追价；等价格回到支撑区或跌破失效位后重新判断。",
        "neutral")


def _pool_for_plan(plan: dict) -> str:
    category = plan.get("category")
    if category == "data_pending":
        return "data_pending"
    if plan.get("role") == "holding":
        return "holding"
    if category == "avoid":
        return "avoid"
    if category in ("pending_buy", "buy_signal"):
        return "buy"
    return "wait"


def buy_zone_position(levels: dict, price: float | None) -> dict | None:
    """当日买入区间与现价的相对位置（纯计算，供看板区间条渲染）。

    区间当日不变，只标注现价在哪：``position`` 取 above / inside / below /
    unknown，``distance_pct`` 是现价相对上沿（above）或下沿（below）的百分比。
    容差与规则一致，贴着上下沿算区间内。没有可用区间返回 ``None``。
    """
    low = alerts._as_float(levels.get("buy_lo"))
    high = alerts._as_float(levels.get("buy_hi"))
    if not low or not high or low <= 0 or high <= 0:
        return None
    if low > high:
        low, high = high, low
    zone = {
        "low": low,
        "high": high,
        "single_point": abs(high - low) < 1e-9,
        "position": "unknown",
        "distance_pct": None,
    }
    if price is None or price <= 0:
        return zone
    tol = alerts.DEFAULT_TOLERANCE
    if price > high * (1 + tol):
        zone.update(position="above", distance_pct=round((price / high - 1) * 100, 2))
    elif price < low * (1 - tol):
        zone.update(position="below", distance_pct=round((price / low - 1) * 100, 2))
    else:
        zone["position"] = "inside"
    return zone


def _reference(support, upper) -> dict | None:
    if support is None:
        return None
    return {"low": support, "high": upper if upper is not None else support}


def _steps_for_plan(plan: dict, current_action_key: str | None) -> list[dict]:
    levels = plan.get("levels") or {}
    category = plan.get("category")
    support = levels.get("s1") or levels.get("buy_lo")
    upper = levels.get("buy_hi") or support
    disabled = category == "data_pending"
    if plan.get("role") != "holding":
        status = (
            "disabled" if disabled
            else "fired" if category == "buy_signal" and current_action_key
            else "watching" if category == "pending_buy"
            else "locked"
        )
        return [
            {
                "id": "open_1", "kind": "open", "label": "第一批建仓",
                "status": status, "reference": _reference(support, upper),
                "trigger": {
                    "type": "support_hold", "support": support, "upper": upper,
                    "confirm_bars": plan.get("confirm_bars") or 2,
                    "confirmed_bars": plan.get("confirmed_bars") or 0,
                },
                "action_key": current_action_key if category == "buy_signal" else None,
            },
            {
                "id": "add_future", "kind": "add", "label": "后续批次",
                "status": "disabled" if disabled else "locked", "reference": None,
                "trigger": {"type": "position_sync"},
                "action_key": None,
            },
        ]

    def risk_status(target: str) -> str:
        if disabled:
            return "disabled"
        if category == target and current_action_key:
            return "fired"
        if category == target == "add":
            return "watching"
        return "locked"

    return [
        {
            "id": "add_1", "kind": "add", "label": "第一批加仓",
            "status": risk_status("add"), "reference": _reference(support, upper),
            "trigger": {
                "type": "support_hold", "support": support, "upper": upper,
                "confirm_bars": plan.get("confirm_bars") or 2,
                "confirmed_bars": plan.get("confirmed_bars") or 0,
            },
            "action_key": current_action_key if category == "add" else None,
        },
        {
            "id": "reduce_1", "kind": "reduce", "label": "减仓警戒",
            "status": risk_status("reduce"),
            "reference": _reference(levels.get("ma5"), levels.get("ma5")),
            "trigger": {"type": "break_below", "level": levels.get("ma5")},
            "action_key": current_action_key if category == "reduce" else None,
        },
        {
            "id": "sell_1", "kind": "sell", "label": "卖出节点",
            "status": risk_status("sell"),
            "reference": _reference(levels.get("s2"), levels.get("s2")),
            "trigger": {"type": "break_below", "level": levels.get("s2")},
            "action_key": current_action_key if category == "sell" else None,
        },
    ]


def _latest_auction(trade_date: str, user_id: int, member_count: int) -> dict:
    alerts.init_db()
    with db.get_conn() as conn:
        row = conn.execute(
            """SELECT slot, delivered, created_at, delivered_at
               FROM alert_auction_digests WHERE trade_date=? AND user_id=?
               ORDER BY created_at DESC, id DESC LIMIT 1""",
            (trade_date, user_id)).fetchone()
    if row is None:
        return {"last_slot": None, "status": "not_due", "member_count": member_count,
                "delivered_at": None}
    return {
        "last_slot": row["slot"],
        "status": "delivered" if int(row["delivered"] or 0) == 1 else "failed",
        "member_count": member_count,
        "delivered_at": row["delivered_at"],
    }


def _acknowledgements(user_id: int) -> dict[int, str]:
    alerts.init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT event_id, acknowledged_at FROM alert_action_acks WHERE user_id=?",
            (user_id,)).fetchall()
    return {int(row["event_id"]): row["acknowledged_at"] for row in rows}


def _mutes(trade_date: str, user_id: int) -> set[str]:
    alerts.init_db()
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT code FROM alert_plan_mutes WHERE trade_date=? AND user_id=?",
            (trade_date, user_id)).fetchall()
    return {row["code"] for row in rows}


def _pos_float(value) -> float | None:
    parsed = alerts._as_float(value)
    return parsed if parsed is not None and parsed > 0 else None


def _orderbook_side(raw_side) -> list[dict]:
    if not isinstance(raw_side, list):
        return []
    out: list[dict] = []
    for item in raw_side[:5]:
        if not isinstance(item, dict):
            continue
        price = alerts._as_float(item.get("price"))
        vol = alerts._as_float(item.get("vol")) or 0.0
        if price is not None and price > 0:
            out.append({"price": price, "vol": max(0.0, vol)})
    return out


def _weibi(bids: list[dict], asks: list[dict]) -> float | None:
    bid_sum = sum(item["vol"] for item in bids)
    ask_sum = sum(item["vol"] for item in asks)
    total = bid_sum + ask_sum
    if total <= 0:
        return None
    return round((bid_sum - ask_sum) / total * 100, 1)


def _axis_rule_item(rule: dict) -> dict:
    return {
        "id": int(rule["id"]),
        "source": rule["source"],
        "line": rule["line"],
        "direction": rule["direction"],
        "price_level": float(rule["price_level"]),
        "status": rule["status"],
        "confirm": rule["confirm"],
        "confirm_bars": int(rule.get("confirm_bars") or 1),
        "confirmed_bars": int(rule.get("confirmed_bars") or 0),
        "fired_at": rule.get("fired_at"),
        "fired_price": alerts._as_float(rule.get("fired_price")),
        "note": rule.get("note") or "",
        "plan_managed": int(rule.get("plan_managed") or 0),
        "notify": int(rule.get("notify") if rule.get("notify") is not None else 1),
    }


def build_dashboard(trade_date: str, user_id: int, *, quotes: dict | None = None,
                    now: datetime | None = None, quote_fn=None) -> dict:
    moment = now or datetime.now(SHANGHAI)
    plan_codes = alerts.get_plan_codes(trade_date, user_id)
    all_rules = alerts.get_rules(trade_date, user_id)
    custom_rules = [
        rule for rule in all_rules
        if rule["source"] == "manual" and int(rule.get("plan_managed") or 0) == 0
    ]
    rules_by_code: dict[str, list[dict]] = {}
    for rule in all_rules:
        if rule.get("line") != "pct":
            rules_by_code.setdefault(rule["code"], []).append(rule)
    codes = sorted(set(plan_codes) | {rule["code"] for rule in custom_rules})
    if quotes is None:
        fetch = quote_fn or alerts.quotes_snapshot
        quotes = fetch(tuple(codes)) if codes else {}
    fresh = {
        code: quote for code, quote in (quotes or {}).items()
        if not alerts.is_stale_quote(quote, trade_date)
    }
    plans = alerts.build_stock_plans(
        trade_date, user_id, quotes=fresh, now=moment)
    sources = alerts.get_plan_sources(trade_date, user_id)
    events = alerts.get_events(trade_date, user_id=user_id)
    acknowledgements = _acknowledgements(user_id)
    mutes = _mutes(trade_date, user_id)
    sources_by_code: dict[str, list[dict]] = {}
    for source in sources:
        if source["source"] == "holding" and source["code"] not in {
                plan["code"] for plan in plans if plan["role"] == "holding"}:
            continue
        sources_by_code.setdefault(source["code"], []).append({
            "id": source["source"],
            "journal_date": source.get("journal_date"),
            "added_at": source.get("created_at"),
        })
    events_by_code: dict[str, list[dict]] = {}
    for event in events:
        events_by_code.setdefault(event["code"], []).append(event)

    stocks: list[dict] = []
    actions: list[dict] = []
    for plan in plans:
        code = plan["code"]
        stock_events = events_by_code.get(code, [])
        current_key = _current_action_key(plan, stock_events)
        pool = _pool_for_plan(plan)
        if pool == "data_pending":
            current_key = None
        role = "holding" if plan["role"] == "holding" else "watch"
        quote_status = "fresh" if plan.get("price") is not None else "missing"
        last_event = stock_events[0] if stock_events else None
        notification = {
            "muted_today": code in mutes,
            "last_event_id": last_event["id"] if last_event else None,
            "last_delivery_status": (
                _delivery_status(last_event) if last_event else None
            ),
            "notified_kinds": list(dict.fromkeys(
                kind for event in stock_events
                if (kind := _event_kind(event)) is not None
            )),
        }
        raw_quote = fresh.get(code) or {}
        bids = _orderbook_side(raw_quote.get("bids"))
        asks = _orderbook_side(raw_quote.get("asks"))
        stock = {
            "code": code,
            "name": plan["name"],
            "role": role,
            "position": plan.get("position"),
            "sources": sources_by_code.get(code) or [{"id": plan.get("plan_owner") or plan["role"]}],
            "plan_owner": plan.get("plan_owner") or plan["role"],
            "pool": pool,
            "state": plan["category"],
            "quote": {
                "price": plan.get("price"), "change_pct": plan.get("change_pct"),
                "open": plan.get("open"), "last_close": plan.get("last_close"),
                "gap_pct": plan.get("gap_pct"), "status": quote_status,
                "high": _pos_float(raw_quote.get("high")),
                "low": _pos_float(raw_quote.get("low")),
                "vol_ratio": _pos_float(raw_quote.get("vol_ratio")),
                "turnover_pct": _pos_float(raw_quote.get("turnover_pct")),
                "amount_wan": _pos_float(raw_quote.get("amount_wan")),
                "amplitude_pct": _pos_float(raw_quote.get("amplitude_pct")),
                "limit_up": _pos_float(raw_quote.get("limit_up")),
                "limit_down": _pos_float(raw_quote.get("limit_down")),
                "bids": bids,
                "asks": asks,
                "weibi": _weibi(bids, asks),
            },
            "axis_rules": [
                _axis_rule_item(rule)
                for rule in rules_by_code.get(code, [])
            ],
            "decision": {
                "label": plan["next_action"], "reason": plan["reason"],
                "current_action_key": current_key,
                "can_trade": pool != "data_pending",
                "disabled_reason": plan["reason"] if pool == "data_pending" else None,
            },
            "guidance": _daily_guidance(plan, stock_events),
            "action_guide": action_guide(plan),
            "levels": plan.get("levels") or {},
            # 线位校验失败的计划不给出区间参考。行情未到（开盘前快照时间戳仍是
            # 上一交易日、停牌）时线位本身有效，区间照常展示，位置标 unknown——
            # 不能按 pool 是否为 data_pending 判断，否则每天开盘前整块区间都会消失
            "buy_zone": (
                None if plan.get("invalid_reason")
                else buy_zone_position(plan.get("levels") or {}, plan.get("price"))),
            # 盘中建议买入区间：下沿 = max(今日开盘价, 五日线含现价)，上沿 = 现价。
            # 线位校验失败的计划不给建议。
            "suggestion": (
                None if plan.get("invalid_reason")
                else alerts.suggest_intraday_zone(
                    plan["role"], plan.get("levels") or {}, fresh.get(code),
                    alerts.prior_closes(code, moment.date().isoformat()))),
            "steps": _steps_for_plan(plan, current_key),
            "evidence": [
                plan["reason"],
                f"规则所有者：{plan.get('plan_owner') or plan['role']}",
                *([f"站稳确认 {plan.get('confirmed_bars') or 0}/{plan.get('confirm_bars') or 2}"]
                  if plan["category"] == "pending_buy" else []),
            ],
            "notification": notification,
            "rule_ids": plan.get("rule_ids") or [],
        }
        stocks.append(stock)

        for event in stock_events:
            if int(event.get("confirmed") or 0) != 1:
                continue
            kind = _event_kind(event)
            if kind is None:
                continue
            key = _action_key(event, kind)
            acked_at = acknowledgements.get(int(event["id"]))
            valid = (
                _custom_event_valid(event, fresh.get(code))
                if kind == "custom"
                else current_key == key and pool != "data_pending"
            )
            status = (
                "handled" if acked_at else
                "pending" if valid else "invalidated"
            )
            if status != "pending":
                continue
            actions.append({
                "event_id": int(event["id"]), "action_key": key,
                "code": code, "name": plan["name"], "kind": kind,
                "label": ACTION_LABEL[kind],
                "reference": _action_reference(event, kind, plan.get("levels") or {}),
                "fired_price": event.get("fired_price"), "fired_at": event["fired_at"],
                "reason": plan["reason"], "status": status,
                "delivery_status": _delivery_status(event),
                "acknowledged_at": acked_at,
            })
    planned_codes = {stock["code"] for stock in stocks}
    for event in events:
        code = event["code"]
        if code in planned_codes or int(event.get("confirmed") or 0) != 1:
            continue
        kind = _event_kind(event)
        event_id = int(event["id"])
        if (kind != "custom" or event_id in acknowledgements
                or not _custom_event_valid(event, fresh.get(code))):
            continue
        actions.append({
            "event_id": event_id,
            "action_key": _action_key(event, kind),
            "code": code, "name": event["name"], "kind": kind,
            "label": ACTION_LABEL[kind],
            "reference": _action_reference(event, kind, {}),
            "fired_price": event.get("fired_price"), "fired_at": event["fired_at"],
            "reason": "自定义规则条件仍然有效", "status": "pending",
            "delivery_status": _delivery_status(event),
            "acknowledged_at": None,
        })
    actions.sort(key=lambda item: item["event_id"], reverse=True)
    actions.sort(key=lambda item: item["fired_at"], reverse=True)
    actions.sort(key=lambda item: ACTION_PRIORITY.get(item["kind"], 9))
    holding_count = sum(1 for plan in plans if plan["role"] == "holding")
    return {
        "version": 1,
        "date": trade_date,
        "as_of": moment.isoformat(timespec="seconds"),
        "market": {
            "phase": "continuous" if alerts.is_trading_now(moment) else "closed",
            "quote_ttl_seconds": 5,
            "stale": bool(plan_codes) and any(code not in fresh for code in plan_codes),
        },
        "summary": {
            "stock_count": len(stocks), "holding_count": holding_count,
            "pending_action_count": len(actions),
        },
        "auction": _latest_auction(trade_date, user_id, len(stocks)),
        "pools": [
            {"id": pool, "count": sum(1 for stock in stocks if stock["pool"] == pool)}
            for pool in POOL_IDS
        ],
        "actions": actions,
        "stocks": stocks,
    }


def acknowledge_action(event_id: int, user_id: int) -> dict | None:
    """Idempotently acknowledge one user's event without changing position or rules."""
    alerts.init_db()
    with db.get_conn() as conn:
        event = conn.execute(
            "SELECT id FROM alert_events WHERE id=? AND user_id=?",
            (event_id, user_id)).fetchone()
        if event is None:
            return None
        conn.execute(
            "INSERT OR IGNORE INTO alert_action_acks (event_id, user_id, acknowledged_at)"
            " VALUES (?,?,datetime('now'))", (event_id, user_id))
        row = conn.execute(
            "SELECT acknowledged_at FROM alert_action_acks WHERE event_id=? AND user_id=?",
            (event_id, user_id)).fetchone()
    return {"ok": True, "event_id": event_id, "acknowledged_at": row["acknowledged_at"]}
