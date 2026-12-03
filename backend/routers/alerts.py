"""盯盘预警路由 — M1 只读查询 + M3 推送验证 + M4 手动规则写操作
+ M5 建议线位（line 扩展 / suggest / PATCH price_level 冻结自动线位）。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel

from cache import ttl_cache
from config import TTL_REALTIME
from routers.admin import require_admin
from routers.auth import optional_user
from services import alert_dashboard
from services import alert_settings
from services import alerts as alerts_service
from services import astock
from services import bark
from services.astock import normalize_code

SHANGHAI = ZoneInfo("Asia/Shanghai")

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


def _parse_date(value: Optional[str]) -> str:
    """缺省取上海自然日；格式非法 400（与 reports 路由口径一致）。"""
    if not value:
        return datetime.now(SHANGHAI).strftime("%Y-%m-%d")
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")


def alerts_admin_user(
    _: str = Depends(require_admin),
    authorization: Optional[str] = Header(default=None),
) -> int:
    """盯盘仅限管理员访问；优先取当前登录的管理员对应前台账号，否则回落绑定账号。"""
    uid = optional_user(authorization)
    if uid is not None:
        return uid
    owner_id = bark.get_owner_user_id()
    if owner_id is None:
        raise HTTPException(status_code=400, detail="请先在管理后台绑定推送归属账号")
    return owner_id


@router.get("/rules")
def rules_route(date: Optional[str] = None, uid: int = Depends(alerts_admin_user)):
    """今日股票计划 + rules/quotes compatibility payloads.

    quotes 走 5s 盯盘专用缓存：前端交易时段 5s 轮询与引擎 tick 同频，
    不额外放大上游请求。
    """
    trade_date = _parse_date(date)
    rows = alerts_service.get_rules(trade_date, uid)
    quotes: dict[str, dict] = {}
    codes = sorted(set(alerts_service.get_plan_codes(trade_date, uid)) | {r["code"] for r in rows})
    snap: dict[str, dict] = {}
    if codes:
        snap = alerts_service.quotes_snapshot(tuple(codes))
        for code in codes:
            quote = snap.get(code) or {}
            quotes[code] = {
                "price": quote.get("price"),
                "change_pct": quote.get("change_pct"),
                "open": quote.get("open"),
                "last_close": quote.get("last_close"),
                "gap_pct": alerts_service._gap_pct(quote),
            }
    plans = alerts_service.build_stock_plans(
        trade_date, uid, quotes=snap)
    return {
        "date": trade_date,
        "rows": rows,
        "quotes": quotes,
        "plans": plans,
        "summary": alerts_service.plan_summary(plans),
    }


@router.post("/sync-holdings")
def sync_holdings_route(date: Optional[str] = None,
                        uid: int = Depends(alerts_admin_user)):
    """Synchronize current holdings into today's plans without sending Bark."""
    trade_date = _parse_date(date)
    return alerts_service.sync_holding_rules(trade_date, user_id=uid)


@router.get("/dashboard")
def dashboard_route(date: Optional[str] = None, uid: int = Depends(alerts_admin_user)):
    """Unified five-pool snapshot; all trading decisions come from the service."""
    return alert_dashboard.build_dashboard(_parse_date(date), uid)


_MARKET_PULSE_SPECS = (
    ("sh000001", "000001", "上证指数"),
    ("sz399001", "399001", "深证成指"),
    ("sz399006", "399006", "创业板指"),
    ("sh000688", "000688", "科创50"),
)


@ttl_cache(TTL_REALTIME)
def _market_pulse_payload() -> dict:
    raw = astock.tencent_index_quote([symbol for symbol, _, _ in _MARKET_PULSE_SPECS])
    indices = []
    for _, code, fallback_name in _MARKET_PULSE_SPECS:
        item = raw.get(code)
        if not item:
            continue
        indices.append({
            "code": code,
            "name": item.get("name") or fallback_name,
            "price": item.get("price"),
            "change_pct": item.get("change_pct"),
        })
    return {"indices": indices}


@router.get("/market-pulse")
def market_pulse_route(uid: int = Depends(alerts_admin_user)):
    """主要指数实时温度条（纯腾讯源，10s 缓存，不触东财限流）。"""
    return _market_pulse_payload()


@router.get("/push-manage")
def push_manage_route(date: Optional[str] = None, uid: int = Depends(alerts_admin_user)):
    """Bark 推送管理：今日会推送的股票聚合（含漏管的自设跨日规则）。"""
    d = _parse_date(date)
    return {"ok": True, "date": d, "rows": alerts_service.push_manage_rows(d, uid)}


@router.post("/actions/{event_id}/ack")
def acknowledge_action_route(event_id: int, uid: int = Depends(alerts_admin_user)):
    result = alert_dashboard.acknowledge_action(event_id, uid)
    if result is None:
        raise HTTPException(status_code=404, detail="提醒事件不存在")
    return result


class ManualMemberBody(BaseModel):
    code: str
    name: Optional[str] = None


class PlanMuteBody(BaseModel):
    muted: bool
    trade_date: Optional[str] = None


@router.post("/members")
def create_member_route(payload: ManualMemberBody, date: Optional[str] = None,
                        uid: int = Depends(alerts_admin_user)):
    try:
        return alerts_service.create_manual_member(
            payload.code, payload.name or "", trade_date=_parse_date(date), user_id=uid)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)


@router.delete("/members/{code}")
def remove_member_route(code: str, date: Optional[str] = None,
                        uid: int = Depends(alerts_admin_user)):
    try:
        return alerts_service.remove_manual_member(
            code, trade_date=_parse_date(date), user_id=uid)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)


@router.put("/members/{code}/mute")
def mute_member_route(code: str, payload: PlanMuteBody,
                      uid: int = Depends(alerts_admin_user)):
    trade_date = _parse_date(payload.trade_date)
    try:
        result = alerts_service.set_plan_mute(uid, trade_date, code, payload.muted)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)
    return {**result, "notification": {"muted_today": payload.muted}}


@router.get("/events")
def events_route(
    date: Optional[str] = None,
    code: Optional[str] = None,
    uid: int = Depends(alerts_admin_user),
):
    trade_date = _parse_date(date)
    normalized = normalize_code(code) if code else None
    return {
        "date": trade_date,
        "rows": alerts_service.get_events(trade_date, normalized or None, uid),
    }


# ── M4 手动规则写操作 + M5 建议线位（line 扩展 / suggest）──────────────


class ManualRuleBody(BaseModel):
    code: str
    name: Optional[str] = None
    line: str = "custom"              # s1 | s2 | ma5 | pct | buy_zone | custom
    direction: Optional[str] = None   # custom/pct 必填；线型线缺省推导，冲突值 400
    price_level: float                # pct 线为阈值百分数（3 = 3%）；buy_zone 为下沿
    price_level_hi: Optional[float] = None  # 仅 buy_zone：区间上沿
    tolerance: Optional[float] = None
    note: Optional[str] = None
    auto_level: Optional[int] = None  # 仅 s1/s2/ma5 可为 1（每日 08:55 自动重算线位）
    recurring: Optional[bool] = None  # True=长期跨日重挂（默认）；False=仅当日


class RulePatchBody(BaseModel):
    status: Optional[str] = None      # paused | armed（journal 规则亦允许 = 当日静音）
    tolerance: Optional[float] = None
    note: Optional[str] = None
    price_level: Optional[float] = None  # 修改即冻结自动线位（auto_level→0）
    direction: Optional[str] = None      # 仅 custom 规则可改，confirm 随之重推导
    recurring: Optional[bool] = None     # 仅当日 ↔ 长期
    materialize_plan: bool = False        # 手动计划线改价时接管为自定规则


def _http_error(exc: alerts_service.RuleError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/rules")
def create_rule_route(payload: ManualRuleBody, uid: int = Depends(alerts_admin_user)):
    """手动添加规则（trade_date=当日；同键非 fired 已存在则幂等返回）。

    line 可为 s1/s2/ma5（观察池语义线，方向/确认固定推导）、pct（涨跌幅
    阈值）、custom（自设价位，direction 必填）；buy_zone（V2）需同时给
    price_level（下沿）与 price_level_hi（上沿），一次建两条并返回 rules 列表。
    """
    if payload.line == "buy_zone":
        try:
            pairs = alerts_service.create_buy_zone_rules(
                code=payload.code, lo=payload.price_level,
                hi=payload.price_level_hi or 0, name=payload.name,
                tolerance=payload.tolerance, note=payload.note,
                recurring=payload.recurring if payload.recurring is not None else True,
                user_id=uid)
        except alerts_service.RuleError as exc:
            raise _http_error(exc)
        return {"ok": True,
                "created_count": sum(1 for _, created in pairs if created),
                "rules": [rule for rule, _ in pairs]}
    try:
        rule, created = alerts_service.create_manual_rule(
            code=payload.code, name=payload.name, line=payload.line,
            direction=payload.direction, price_level=payload.price_level,
            tolerance=payload.tolerance, note=payload.note,
            auto_level=payload.auto_level,
            recurring=payload.recurring if payload.recurring is not None else True,
            user_id=uid)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)
    return {"ok": True, "created": created, "rule": rule}


@router.patch("/rules/{rule_id}")
def patch_rule_route(rule_id: int, payload: RulePatchBody,
                     uid: int = Depends(alerts_admin_user)):
    """manual 规则暂停/恢复、改容差/备注/线位/方向/有效期；journal 规则
    仅允许 status（V2 当日静音，次日同步自然重建）。

    改线位（price_level）即冻结自动线位：auto_level 置 0，次日 08:55
    克隆重算不再覆盖用户改过的值。手动计划线需显式 materialize_plan=true，
    保存后转为自定规则，每日手动计划同步不再生成同键自动线。
    """
    try:
        rule = alerts_service.update_manual_rule(
            rule_id, status=payload.status, tolerance=payload.tolerance,
            note=payload.note, price_level=payload.price_level,
            direction=payload.direction, recurring=payload.recurring,
            materialize_plan=payload.materialize_plan, user_id=uid)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)
    return {"ok": True, "rule": rule}


@router.get("/suggest")
def suggest_route(code: str, uid: int = Depends(alerts_admin_user)):
    """建议线位（PRD R9）：按观察池语义算 s1/s2/ma5/买入区间预填表单。

    数据不足（<5 根日K）或上游失败 → 200 + {ok: False, reason}——配置或
    数据问题不是服务端错误，表单降级为纯手填，不该 500。
    """
    return alerts_service.suggest_levels(code)


@router.delete("/rules/{rule_id}")
def delete_rule_route(rule_id: int, uid: int = Depends(alerts_admin_user)):
    """删除 manual 规则（journal 规则 403；历史事件保留供复盘）。

    删除手动计划线会同时写入同键静音，之后每日同步不再自动生成该线。
    """
    try:
        alerts_service.delete_manual_rule(rule_id, user_id=uid)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)
    return {"ok": True, "id": rule_id}


class TestPushBody(BaseModel):
    title: Optional[str] = None
    body: Optional[str] = None
    sound: Optional[str] = None   # V2：预览面板"发送到手机"透传真实铃声
    group: Optional[str] = None
    url: Optional[str] = None


@router.post("/test-push")
def test_push_route(
    payload: Optional[TestPushBody] = None, uid: int = Depends(alerts_admin_user)
):
    """发一条测试推送验证 Bark 配置（AC3）；V2 起可透传 sound/group/url，
    供推送预览面板"发送到手机"用真实模板对照。

    BARK_KEY 未配置 → 200 + ok=False + 明确提示（配置问题不是服务端错误，
    不该 500）。同步 handler 走 FastAPI 线程池，阻塞重试不卡事件循环。
    """
    if not bark.bark_configured():
        return {"ok": False, "delivered": 0,
                "message": "BARK_KEY 未配置：请在 backend/.env 设置 BARK_KEY 后重启后端"}
    title = (payload.title if payload and payload.title else "").strip() or "盯盘推送测试"
    body = (payload.body if payload and payload.body else "").strip() \
        or "Bark 推送链路验证：收到本条即说明盯盘推送已生效。"
    ok = bark.send_bark(
        title, body,
        sound=(payload.sound if payload and payload.sound else None) or None,
        group=(payload.group if payload and payload.group else None) or "盯盘",
        url=(payload.url if payload and payload.url else None) or None)
    message = ("推送成功，请在 iPhone 上查收" if ok else
               "推送失败（已重试 3 次）：请检查 BARK_KEY 是否正确、服务器能否访问 api.day.app")
    return {"ok": ok, "delivered": 1 if ok else 0, "message": message}


# ── V2 推送配置 + 预览（M1：全局一套模板，所见即所得）──────────────────


@router.get("/settings")
def get_settings_route(uid: int = Depends(alerts_admin_user)):
    """当前推送配置 + 铃声清单 + 默认值（前端下拉与"恢复默认"一次拉齐）。"""
    return {
        "settings": alert_settings.get_settings(uid),
        "sounds": list(alert_settings.BARK_SOUNDS),
        "defaults": alert_settings.DEFAULT_SETTINGS,
    }


@router.put("/settings")
def put_settings_route(payload: dict, uid: int = Depends(alerts_admin_user)):
    """部分更新推送配置（白名单键值；非法键/值 400），返回保存后的全量配置。"""
    try:
        settings = alert_settings.save_settings(uid, payload)
    except alert_settings.SettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return {"ok": True, "settings": settings}


class PreviewItemBody(BaseModel):
    line: str = "custom"                # s1 | s2 | ma5 | buy_zone | pct | custom
    direction: str = "break_below"
    price_level: float
    tolerance: Optional[float] = None
    note: Optional[str] = None
    fired_price: Optional[float] = None  # 显式给值优先于实时行情（"若在此价触发"）


class PreviewBody(BaseModel):
    code: str
    name: Optional[str] = None
    items: list[PreviewItemBody]
    use_live: bool = True               # 拉实时行情填充现价/涨跌幅/量比/涨跌停


@router.post("/preview")
def preview_route(payload: PreviewBody, uid: int = Depends(alerts_admin_user)):
    """推送预览：与引擎实际推送同一渲染函数 + 当前配置 + 实时行情。

    交易时段内外都可预览（行情源节假日停在上个交易日收盘，属正常）；
    行情拉不到时以线位代替现价渲染模板，不 500。
    """
    try:
        return alerts_service.build_push_preview(
            uid, payload.code,
            [item.model_dump() for item in payload.items],
            name=(payload.name or "").strip(), use_live=payload.use_live)
    except alerts_service.RuleError as exc:
        raise _http_error(exc)


@router.get("/events/{event_id}/push")
def event_push_route(event_id: int, uid: int = Depends(alerts_admin_user)):
    """历史事件重放：按当前配置渲染"当时那条推送"的全文（调模板对照用）。"""
    event = alerts_service.get_event(event_id, uid)
    if event is None:
        raise HTTPException(status_code=404, detail="触发事件不存在")
    return alerts_service.replay_event_push(event)
