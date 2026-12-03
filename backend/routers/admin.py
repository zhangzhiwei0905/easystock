"""管理员端路由 — 独立鉴权、大模型配置、提示词管理、用户活跃与持仓透视。"""
from __future__ import annotations

import copy
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel

from services import admin as admin_service
from services import alert_settings, auth as auth_service, bark, db, llm_config, news_push

router = APIRouter(prefix="/api/admin", tags=["admin"])


class AdminLoginReq(BaseModel):
    password: str


class LlmConfigPatch(BaseModel):
    provider_name: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    clear_api_key: bool = False
    model: Optional[str] = None
    timeout_seconds: Optional[int] = None
    default_temperature: Optional[float] = None


class LlmProbeReq(BaseModel):
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None


class PromptUpdateReq(BaseModel):
    system_prompt: str


class RegistrationToggleReq(BaseModel):
    enabled: bool


class PasswordChangeReq(BaseModel):
    old_password: str
    new_password: str


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _client_ip(request: Request) -> str:
    host = request.client.host if request.client else ""
    if host in ("127.0.0.1", "::1", ""):
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return host or "unknown"


def require_admin(
    authorization: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
) -> str:
    for candidate in ((x_admin_token or "").strip(), _bearer(authorization)):
        if candidate and admin_service.resolve_admin_token(candidate):
            return candidate
    bearer = _bearer(authorization)
    if bearer:
        uid = auth_service.resolve_token(bearer)
        if uid is not None and auth_service.is_user_admin(uid):
            return f"user:{uid}"
    raise HTTPException(status_code=401, detail="管理员未登录或会话已过期")


@router.post("/login")
def admin_login(req: AdminLoginReq, request: Request):
    client_ip = _client_ip(request)
    try:
        admin_service.check_login_rate_limit(client_ip)
    except admin_service.AdminRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    if not admin_service.verify_admin_password(req.password):
        admin_service.record_login_failure(client_ip)
        raise HTTPException(status_code=401, detail="管理员密码错误")

    admin_service.clear_login_failure(client_ip)
    token = admin_service.create_admin_session()
    return {"ok": True, "token": token}


@router.get("/me")
def admin_me(_: str = Depends(require_admin)):
    return {"ok": True, "password_source": admin_service.password_source()}


@router.post("/logout")
def admin_logout(token: str = Depends(require_admin)):
    if not token.startswith("user:"):
        admin_service.revoke_admin_token(token)
    return {"ok": True}


@router.get("/overview")
def overview(_: str = Depends(require_admin)):
    return admin_service.get_overview()


@router.get("/users")
def list_users(
    q: str = "",
    sort: str = "last_active",
    _: str = Depends(require_admin),
):
    return {"users": admin_service.list_users_overview(q=q, sort=sort)}


@router.get("/users/{user_id}/detail")
def user_detail(user_id: int, _: str = Depends(require_admin)):
    detail = admin_service.get_user_detail(user_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="用户不存在")
    return detail


@router.get("/llm/config")
def get_llm_config(_: str = Depends(require_admin)):
    return llm_config.get_public_config()


@router.put("/llm/config")
def update_llm_config(req: LlmConfigPatch, _: str = Depends(require_admin)):
    payload = req.model_dump(exclude_unset=True)
    try:
        cfg = llm_config.save_config(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "config": cfg}


@router.post("/llm/models")
def fetch_llm_models(req: LlmProbeReq, _: str = Depends(require_admin)):
    return llm_config.fetch_models(base_url=req.base_url, api_key=req.api_key)


@router.post("/llm/test")
def test_llm_connection(req: LlmProbeReq, _: str = Depends(require_admin)):
    return llm_config.test_connection(
        base_url=req.base_url,
        api_key=req.api_key,
        model=req.model,
    )


@router.get("/llm/logs")
def get_llm_logs(
    user_id: Optional[int] = None,
    scene: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _: str = Depends(require_admin),
):
    return llm_config.query_usage_logs(
        user_id=user_id,
        scene=scene,
        limit=limit,
        offset=offset,
    )


@router.get("/prompts")
def list_prompts(_: str = Depends(require_admin)):
    return {"prompts": llm_config.list_prompts()}


@router.put("/prompts/{scene}")
def update_prompt(scene: str, req: PromptUpdateReq, _: str = Depends(require_admin)):
    try:
        prompt = llm_config.save_prompt(scene, req.system_prompt)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "prompt": prompt}


@router.post("/prompts/{scene}/reset")
def reset_prompt(scene: str, _: str = Depends(require_admin)):
    try:
        prompt = llm_config.reset_prompt(scene)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "prompt": prompt}


@router.get("/security")
def get_security(_: str = Depends(require_admin)):
    return {
        "registration_enabled": admin_service.is_registration_enabled(),
        "password_source": admin_service.password_source(),
    }


@router.put("/security/registration")
def set_registration(req: RegistrationToggleReq, _: str = Depends(require_admin)):
    enabled = admin_service.set_registration_enabled(req.enabled)
    return {"ok": True, "registration_enabled": enabled}


@router.post("/security/password")
def change_password(req: PasswordChangeReq, token: str = Depends(require_admin)):
    try:
        admin_service.change_admin_password(
            req.old_password,
            req.new_password,
            keep_token=token,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/security/logout-all")
def logout_all_sessions(token: str = Depends(require_admin)):
    admin_service.revoke_all_admin_sessions(keep_token=token)
    return {"ok": True}


class AdminBarkConfigUpdate(BaseModel):
    channel: Optional[dict] = None
    news_push: Optional[dict] = None
    alert_push: Optional[dict] = None


class AdminBarkTestReq(BaseModel):
    bark_key: Optional[str] = None
    server_url: Optional[str] = None
    kind: str = "general"
    sound: Optional[str] = None


def _recent_bark_events(owner_id: Optional[int], limit: int = 20) -> list[dict]:
    if owner_id is None:
        return []
    events: list[dict] = []
    try:
        for ev in news_push.list_recent_events(owner_id, limit=limit):
            events.append({
                "id": f"news-{ev['id']}",
                "kind": "news",
                "code": ev["stock_code"],
                "name": ev["stock_name"],
                "title": ev["title"],
                "detail": ev["source_label"] or "持仓快讯",
                "delivered": ev["delivered"],
                "created_at": ev["created_at"],
            })
    except sqlite3.OperationalError:
        pass
    try:
        with db.get_conn() as conn:
            rows = conn.execute(
                """SELECT id, code, name, line, direction, price_level, fired_price,
                          fired_at, delivered
                     FROM alert_events
                    WHERE user_id=?
                    ORDER BY id DESC LIMIT ?""",
                (owner_id, limit),
            ).fetchall()
        for r in rows:
            ts = str(r["fired_at"] or "")[:19].replace("T", " ")
            fired_p = r["fired_price"]
            detail = f"{r['line']} · {r['direction']} · 线位 {r['price_level']}"
            if fired_p is not None:
                detail += f" → {fired_p}"
            events.append({
                "id": f"alert-{r['id']}",
                "kind": "alert",
                "code": r["code"],
                "name": r["name"],
                "title": f"{r['name']}({r['code']}) 盯盘触发",
                "detail": detail,
                "delivered": bool(r["delivered"]),
                "created_at": ts,
            })
    except sqlite3.OperationalError:
        pass
    events.sort(key=lambda item: item["created_at"], reverse=True)
    return events[:limit]


def _bark_overview_payload() -> dict:
    channel = bark.get_public_config()
    owner_id = channel.get("owner_user_id")
    if owner_id is not None:
        today = news_push._now_shanghai().strftime("%Y-%m-%d")
        news_cfg = {
            **news_push.get_settings(owner_id),
            "pushed_today": news_push.count_delivered_today(owner_id, today),
        }
        alert_cfg = alert_settings.get_settings(owner_id)
    else:
        news_cfg = {**news_push.DEFAULT_PUSH_SETTINGS, "pushed_today": 0}
        alert_cfg = copy.deepcopy(alert_settings.DEFAULT_SETTINGS)

    return {
        "channel": channel,
        "news_push": news_cfg,
        "alert_push": alert_cfg,
        "sounds": list(alert_settings.BARK_SOUNDS),
        "recent_events": _recent_bark_events(owner_id, limit=20),
    }


@router.get("/bark/config")
def get_bark_config(_: str = Depends(require_admin)):
    return _bark_overview_payload()


@router.put("/bark/config")
def update_bark_config(req: AdminBarkConfigUpdate, _: str = Depends(require_admin)):
    try:
        if req.channel is not None:
            bark.save_channel_config(req.channel)
        owner_id = bark.get_owner_user_id()
        if req.news_push is not None:
            if owner_id is None:
                raise HTTPException(status_code=400, detail="暂无可绑定的前台账号，请先注册一个账号")
            saved_news = news_push.save_settings(owner_id, req.news_push)
            if "enabled" in req.news_push:
                bark.save_channel_config({"news_push_enabled": bool(saved_news["enabled"])})
        if req.alert_push is not None:
            if owner_id is None:
                raise HTTPException(status_code=400, detail="暂无可绑定的前台账号，请先注册一个账号")
            alert_settings.save_settings(owner_id, req.alert_push)
    except HTTPException:
        raise
    except (ValueError, alert_settings.SettingsError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, **_bark_overview_payload()}


@router.post("/bark/test")
def test_bark_push(req: AdminBarkTestReq, _: str = Depends(require_admin)):
    raw_key = (req.bark_key or "").strip()
    server_url = (req.server_url or "").strip()
    if not raw_key and not bark.bark_configured():
        return {"ok": False, "message": "请先填写 Bark Key 或在环境变量配置 BARK_KEY"}

    kind = (req.kind or "general").strip()
    if kind == "news":
        title = "[持仓快讯测试] EasyStock 推送正常"
        body = "后续命中管理员绑定账号持仓/自选的重要快讯将通过此通道发送。"
        group = "持仓快讯"
    elif kind == "alert":
        title = "[盯盘预警测试] EasyStock 推送正常"
        body = "后续命中管理员盯盘线位的提醒将通过此通道发送。"
        group = "盯盘"
    else:
        title = "EasyStock · Bark 通道验证"
        body = "收到本条消息说明管理后台 Bark 推送通道已连通。"
        group = "EasyStock"

    try:
        ok = bark.send_bark(
            title,
            body,
            sound=(req.sound or "").strip() or None,
            group=group,
            endpoint_override=server_url or None,
            key_override=raw_key or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "ok": ok,
        "message": "测试推送已发出，请在 iPhone 上查收"
        if ok
        else "Bark 推送失败（已重试 3 次），请检查 Key / 服务地址 / 服务器网络",
    }
