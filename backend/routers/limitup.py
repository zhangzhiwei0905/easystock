"""涨停连板天梯路由 — 按连板数分层展示当日涨停板。公开数据，不需要登录。

数据来自东财三个股池（涨停 / 炸板 / 跌停），全部经 astock.em_get 串行限流。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter

from cache import ttl_cache
from config import TTL_BOARD, TTL_INTRADAY
from services import astock

router = APIRouter(prefix="/api/limitup", tags=["limitup"])

SH_INDEX_SYMBOL = "sh000001"   # tencent_index_quote 需要带市场前缀
SH_INDEX_CODE = "000001"       # 返回结果按纯代码索引

# 集合竞价就封住、且全天没炸过 → 一字板。
# 只看 zbc==0 不够（首板里六成以上都没炸过），fbt 的上界才是把「竞价封板」
# 和「开盘后才封」区分开的条件：东财对竞价封板给 92500~93000，开盘后封板
# 从 93003 起跳。阈值取 93000（含）。
YIZI_MAX_FIRST_SEAL = 93000

_INDUSTRY_TOP_N = 8

# 空池不能进缓存：拿不到数据和「今天真的没有涨停」在接口层面长得一样，
# 一旦把空结果缓存住，接下来整个 TTL 窗口内页面都是空的（routers/discover.py
# 的 _board_index 记录过同一个坑）。ttl_cache 没法拒绝写入，所以这里在被缓存的
# 函数内部兜住：空结果时回退到上一次的好数据，让写进缓存的值始终非空。
#
# 整份 payload 放在单个 key 下、整体替换（跟 discover.py 的 _board_index_cache 一样）：
# ttl_cache 在锁外求值，两个请求可能并发跑到这里，逐字段改会让并发读者看到半份数据。
_last_good: dict = {"payload": None}


def _fmt_seal_time(raw) -> str:
    """封板时间 HHMMSS 整数 → HH:MM。93000 → 09:30，134751 → 13:47。

    缺失 / 0 / 超范围一律返回空串，让前端自己决定占位，别渲染出 00:00 这种假时间。
    """
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    digits = str(value).zfill(6)
    if len(digits) != 6:
        return ""
    return f"{digits[:2]}:{digits[2:4]}"


def _num(raw, default: float = 0.0) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _is_today(trade_date: str) -> bool:
    """trade_date 形如 2026-07-27。"""
    try:
        return datetime.strptime(trade_date, "%Y-%m-%d").date() == datetime.now().date()
    except (TypeError, ValueError):
        return False


def _boards(row: dict) -> int:
    """连板数，归一到 >=1。

    lbc 缺失或为 0 时都算首板：否则会分裂出 0 和 1 两个都叫「首板」的层级，
    前端按 boards 做 key 会渲染出两行首板。
    """
    return max(1, int(_num(row.get("lbc"), 1)))


def _stock(row: dict) -> dict:
    """涨停池一行 → 前端格子。p 是 ×1000 的整数，fund/amount 单位是元。"""
    first_seal = int(_num(row.get("fbt")))
    broken_times = int(_num(row.get("zbc")))
    return {
        "code": str(row.get("c", "")),
        "name": row.get("n", ""),
        "industry": row.get("hybk", ""),
        "price": round(_num(row.get("p")) / 1000, 2),
        "change_pct": round(_num(row.get("zdp")), 2),
        "turnover_pct": round(_num(row.get("hs")), 2),
        "amount_yi": round(_num(row.get("amount")) / 1e8, 2),
        "seal_fund_yi": round(_num(row.get("fund")) / 1e8, 2),
        "seal_time": _fmt_seal_time(row.get("lbt")),
        "first_seal_time": _fmt_seal_time(row.get("fbt")),
        "broken_times": broken_times,
        "broken": broken_times > 0,
        # first_seal 必须 > 0：缺失/0 是没拿到封板时间，不能当成竞价封板
        "is_yizi": 0 < first_seal <= YIZI_MAX_FIRST_SEAL and broken_times == 0,
        "boards": _boards(row),
    }


def _build_tiers(rows: list[dict]) -> list[dict]:
    """按连板数分层，高板在前、首板收尾；层内按最后封板时间从早到晚。"""
    grouped: dict[int, list[dict]] = {}
    for row in rows:
        stock = _stock(row)
        grouped.setdefault(stock["boards"], []).append((stock, _num(row.get("lbt"))))
    tiers = []
    for boards in sorted(grouped, reverse=True):
        ordered = [s for s, _ in sorted(grouped[boards], key=lambda pair: pair[1])]
        tiers.append({
            "boards": boards,
            "label": "首板" if boards <= 1 else f"{boards}板",
            "count": len(ordered),
            "stocks": ordered,
        })
    return tiers


def _industries(rows: list[dict], top_n: int = _INDUSTRY_TOP_N) -> list[dict]:
    """首板的行业分布：取前 top_n，其余合并成「其他」。"""
    counts: dict[str, int] = {}
    for row in rows:
        if _boards(row) > 1:
            continue
        name = row.get("hybk") or "未分类"
        counts[name] = counts.get(name, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    top = [{"name": n, "count": c} for n, c in ranked[:top_n]]
    rest = sum(c for _, c in ranked[top_n:])
    if rest:
        top.append({"name": "其他", "count": rest})
    return top


@ttl_cache(TTL_INTRADAY)
def _secondary_counts(trade_date: str) -> tuple[int, int]:
    """炸板 / 跌停家数，缓存周期比天梯本身长。

    em_get 按主机串行（1.0s 一次，全部股池走同一 push2ex 主机），前端 60s 轮询而
    天梯缓存只有 30s，等于每次轮询都要重新拉一遍。这两个池子只喂顶部统计条、变化也慢，单独用 TTL_INTRADAY
    缓存后稳定态下每次刷新只占 1 次 em_get 而不是 3 次，少抢其它页面的配额。
    代价是这两个数字最多滞后 2 分钟，对情绪指标可以接受。
    """
    return (len(astock.eastmoney_pool("zb", trade_date)),
            len(astock.eastmoney_pool("dt", trade_date)))


def _stats(zt_rows: list[dict], broken: int, limit_down: int) -> dict:
    limit_up = len(zt_rows)
    consecutive = sum(1 for r in zt_rows if _boards(r) >= 2)
    attempts = limit_up + broken
    return {
        "limit_up": limit_up,
        "consecutive": consecutive,
        "broken": broken,
        "limit_down": limit_down,
        # 封板率 = 收盘仍封住 / 当日曾涨停，衡量赚钱效应
        "seal_rate": round(limit_up / attempts * 100, 1) if attempts else None,
    }


@router.get("/ladder")
@ttl_cache(TTL_BOARD)
def ladder():
    """连板天梯：按连板数分层的当日涨停板 + 情绪统计 + 首板行业分布。

    盘前 / 周末 / 节假日今天的池子是空的，自动回退到最近有数据的交易日，
    并用 is_today 告诉前端展示的是不是当天。
    """
    trade_date, zt_rows = astock.resolve_pool_trade_date()
    if not zt_rows:
        # 上游不可用或确实没数据：返回上一次的好数据（如果有），避免把空结果写进缓存
        stale = _last_good["payload"]
        if not stale:
            return {"trade_date": "", "weekday": "", "is_today": False, "index": None,
                    "stats": _stats([], 0, 0), "industries": [], "tiers": []}
        # is_today 是当初构建时算的：进程跨过零点后原样返回会把昨天的盘面说成今天。
        # 按当前日期重算，让前端的「非当日」提示条能正确出现。
        return {**stale, "is_today": _is_today(stale.get("trade_date", ""))}

    broken, limit_down = _secondary_counts(trade_date)
    day = datetime.strptime(trade_date, "%Y%m%d")
    payload = {
        "trade_date": day.strftime("%Y-%m-%d"),
        "weekday": "周" + "一二三四五六日"[day.weekday()],
        "is_today": day.date() == datetime.now().date(),
        "index": astock.tencent_index_quote([SH_INDEX_SYMBOL]).get(SH_INDEX_CODE) or None,
        "stats": _stats(zt_rows, broken, limit_down),
        "industries": _industries(zt_rows),
        "tiers": _build_tiers(zt_rows),
    }
    _last_good["payload"] = payload
    return payload
