"""实时财经快讯路由 — 多源快讯、AI 速览与持仓快讯 Bark 推送配置。"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from routers.admin import require_admin
from routers.auth import optional_user
from services import alert_settings, bark
from services import news as news_service
from services import news_push as news_push_service

router = APIRouter(prefix="/api/news", tags=["news"])

_VALID_SOURCES = {"all", *news_service.SOURCES}
_VALID_CATEGORIES = set(news_service.CATEGORIES)
_VALID_DIGEST_SCOPES = {"all", "important", "mine"}


class DigestRequest(BaseModel):
    scope: str = "all"
    force: bool = False


class PushSettingsPatch(BaseModel):
    enabled: Optional[bool] = None
    scope: Optional[str] = None
    important_only: Optional[bool] = None
    daily_cap: Optional[int] = None
    sound: Optional[str] = None


@router.get("/feed")
def feed(
    source: str = "all",
    category: str = "all",
    important_only: bool = False,
    mine_only: bool = False,
    q: str = "",
    before: Optional[int] = None,
    limit: int = Query(50, ge=1, le=150),
    refresh: bool = False,
    uid: Optional[int] = Depends(optional_user),
):
    if source not in _VALID_SOURCES:
        raise HTTPException(status_code=400, detail=f"不支持的新闻源: {source}")
    if category not in _VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"不支持的分类: {category}")
    if mine_only and uid is None:
        raise HTTPException(status_code=401, detail="请先登录后使用「与我相关」筛选")
    return news_service.get_news_feed(
        source=source,
        category=category,
        important_only=important_only,
        q=q,
        before=before,
        limit=limit,
        force_refresh=refresh,
        user_id=uid,
        mine_only=mine_only,
    )


@router.post("/ai-digest")
def ai_digest(
    req: DigestRequest,
    uid: Optional[int] = Depends(optional_user),
):
    if req.scope not in _VALID_DIGEST_SCOPES:
        raise HTTPException(status_code=400, detail=f"不支持的速览范围: {req.scope}")
    if req.scope == "mine" and uid is None:
        raise HTTPException(status_code=401, detail="请先登录后生成「与我相关」速览")
    return news_service.generate_news_digest(
        scope=req.scope,
        user_id=uid,
        force=req.force,
    )


def _push_owner_uid() -> int:
    uid = bark.get_owner_user_id()
    if uid is None:
        raise HTTPException(status_code=400, detail="请先在管理后台绑定推送归属账号")
    return uid


@router.get("/push/settings")
def get_push_settings(_: str = Depends(require_admin)):
    uid = _push_owner_uid()
    today = news_push_service._now_shanghai().strftime("%Y-%m-%d")
    return {
        "settings": news_push_service.get_settings(uid),
        "bark_configured": bark.bark_configured(),
        "pushed_today": news_push_service.count_delivered_today(uid, today),
        "recent_events": news_push_service.list_recent_events(uid, limit=15),
        "sounds": list(alert_settings.BARK_SOUNDS),
    }


@router.put("/push/settings")
def update_push_settings(
    req: PushSettingsPatch,
    _: str = Depends(require_admin),
):
    uid = _push_owner_uid()
    payload = req.model_dump(exclude_none=True)
    if not payload:
        raise HTTPException(status_code=400, detail="没有可保存的配置项")
    try:
        saved = news_push_service.save_settings(uid, payload)
        if "enabled" in payload:
            bark.save_channel_config({"news_push_enabled": bool(saved["enabled"])})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "settings": saved}


@router.post("/push/test")
def test_push(_: str = Depends(require_admin)):
    uid = _push_owner_uid()
    return news_push_service.send_test_push(uid)
