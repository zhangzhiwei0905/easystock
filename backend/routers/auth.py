"""认证路由 — 多渠道注册/登录（密码/短信/邮箱/Linux.do）、个人资料与绑定、活跃心跳。"""
from __future__ import annotations

import logging
import re
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

import config
from services import admin as admin_service
from services import aliyun_sms, auth, email_otp, linuxdo_oauth
from services.ratelimit import rate_limited

logger = logging.getLogger("easystock.auth")

router = APIRouter(prefix="/api/auth", tags=["auth"])

_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class Credentials(BaseModel):
    username: str
    password: str


class HeartbeatReq(BaseModel):
    path: str = ""
    seconds: int = 60


class ProfilePatchReq(BaseModel):
    display_name: str


class PasswordUpdateReq(BaseModel):
    new_password: str
    old_password: Optional[str] = None


class SmsSendReq(BaseModel):
    phone: str
    purpose: str = "login"


class SmsVerifyReq(BaseModel):
    phone: str
    code: str


class EmailSendReq(BaseModel):
    email: str
    purpose: str = "login"


class EmailVerifyReq(BaseModel):
    email: str
    code: str


class OAuthExchangeReq(BaseModel):
    ticket: str


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def current_user(authorization: Optional[str] = Header(default=None)) -> int:
    uid = auth.resolve_token(_bearer(authorization))
    if uid is None:
        raise HTTPException(status_code=401, detail="未授权或登录已过期")
    return uid


def optional_user(authorization: Optional[str] = Header(default=None)) -> Optional[int]:
    """可选鉴权：有有效 Bearer token 时返回 user_id，否则返回 None。"""
    return auth.resolve_token(_bearer(authorization))


@router.get("/providers")
def providers():
    """探测后端已开启的认证通道，前端据此展示对应入口。"""
    return {
        "password": config.password_login_enabled(),
        "sms": aliyun_sms.sms_configured() or config.otp_dev_allow(),
        "email": email_otp.email_configured() or config.otp_dev_allow(),
        "linuxdo": linuxdo_oauth.linuxdo_configured(),
        "registration_enabled": admin_service.is_registration_enabled(),
    }


@router.post("/register")
def register(req: Credentials):
    if not config.password_login_enabled():
        raise HTTPException(status_code=403, detail="已关闭账号密码登录，请使用手机验证码、邮箱验证码或 Linux.do 登录")
    if not admin_service.is_registration_enabled():
        raise HTTPException(status_code=403, detail="管理员已关闭新用户注册")
    try:
        uid = auth.register(req.username, req.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    token = auth.create_session(uid)
    return {
        "ok": True,
        "token": token,
        "username": req.username,
        "display_name": req.username,
    }


@router.post("/login")
def login(req: Credentials):
    if not config.password_login_enabled():
        raise HTTPException(status_code=403, detail="已关闭账号密码登录，请使用手机验证码、邮箱验证码或 Linux.do 登录")
    uid = auth.verify_credentials(req.username, req.password)
    if uid is None:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token = auth.create_session(uid)
    profile = auth.get_user_profile(uid) or {}
    return {
        "ok": True,
        "token": token,
        "username": profile.get("username") or req.username,
        "display_name": profile.get("display_name") or req.username,
    }


@router.get("/me")
def me(authorization: Optional[str] = Header(default=None)):
    uid = current_user(authorization)
    profile = auth.get_user_profile(uid)
    if not profile:
        raise HTTPException(status_code=401, detail="账号不存在")
    return profile


@router.patch("/profile")
def update_profile(req: ProfilePatchReq, uid: int = Depends(current_user)):
    try:
        display_name = auth.update_display_name(uid, req.display_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "display_name": display_name, "profile": auth.get_user_profile(uid)}


@router.post("/password")
def update_password(req: PasswordUpdateReq, uid: int = Depends(current_user)):
    try:
        auth.set_or_change_password(uid, req.new_password, req.old_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "profile": auth.get_user_profile(uid)}


@router.post("/logout")
def logout(authorization: Optional[str] = Header(default=None)):
    token = _bearer(authorization)
    if token:
        auth.revoke_token(token)
    return {"ok": True}


@router.post("/heartbeat")
def heartbeat(req: HeartbeatReq, uid: int = Depends(current_user)):
    res = admin_service.record_user_heartbeat(uid, path=req.path, seconds=req.seconds)
    return {"ok": True, **res}


# ── 手机短信验证码（阿里云号码认证服务） ────────────────────────────


@router.post("/sms/send")
async def sms_send(request: Request, req: SmsSendReq):
    phone = req.phone.strip()
    if rate_limited(f"sms-send:{_client_ip(request)}", 10, 3600_000):
        raise HTTPException(status_code=429, detail="发送太频繁了，请稍后再试")
    if not _PHONE_RE.match(phone):
        raise HTTPException(status_code=400, detail="请输入有效的 11 位中国大陆手机号")
    if rate_limited(f"sms-target:{phone}", 8, 24 * 3600_000):
        raise HTTPException(status_code=429, detail="该手机号今日验证码次数已达上限")

    existing = auth.find_user_by_phone(phone)
    if req.purpose == "login" and existing is None and not admin_service.is_registration_enabled():
        raise HTTPException(status_code=403, detail="管理员已关闭新用户注册")

    sent = await aliyun_sms.send_otp_sms(phone)
    if not sent.get("ok"):
        error = str(sent.get("error") or "短信发送失败")
        raise HTTPException(status_code=429 if "频繁" in error else 503, detail=error)

    resp: dict = {"ok": True, "registered": existing is not None}
    if sent.get("dev_code"):
        resp["dev_code"] = sent["dev_code"]
    return resp


@router.post("/sms/login")
async def sms_login(request: Request, req: SmsVerifyReq):
    phone = req.phone.strip()
    code = req.code.strip()
    if rate_limited(f"sms-login:{_client_ip(request)}", 20, 15 * 60_000):
        raise HTTPException(status_code=429, detail="尝试次数过多，请稍后再试")
    if not _PHONE_RE.match(phone) or not code:
        raise HTTPException(status_code=400, detail="请填写正确的手机号和验证码")

    if not await aliyun_sms.verify_otp_sms(phone, code):
        raise HTTPException(status_code=401, detail="验证码错误或已过期")

    try:
        uid, username, display_name, is_new = auth.find_or_create_phone_user(
            phone, allow_register=admin_service.is_registration_enabled()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    token = auth.create_session(uid)
    return {
        "ok": True,
        "token": token,
        "username": username,
        "display_name": display_name,
        "is_new_user": is_new,
    }


@router.post("/bind/phone")
async def bind_phone(req: SmsVerifyReq, uid: int = Depends(current_user)):
    phone = req.phone.strip()
    code = req.code.strip()
    if not _PHONE_RE.match(phone) or not code:
        raise HTTPException(status_code=400, detail="请填写正确的手机号和验证码")
    if not await aliyun_sms.verify_otp_sms(phone, code):
        raise HTTPException(status_code=401, detail="验证码错误或已过期")
    try:
        res = auth.bind_phone(uid, phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "merged": bool(res.get("merged")), "profile": auth.get_user_profile(uid)}


# ── 邮箱验证码（163 / Gmail / QQ SMTP） ─────────────────────────────


@router.post("/email/send")
async def email_send(request: Request, req: EmailSendReq):
    email = req.email.strip().lower()
    if rate_limited(f"email-send:{_client_ip(request)}", 10, 3600_000):
        raise HTTPException(status_code=429, detail="发送太频繁了，请稍后再试")
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="请输入有效的邮箱地址")
    if rate_limited(f"email-target:{email}", 10, 24 * 3600_000):
        raise HTTPException(status_code=429, detail="该邮箱今日验证码次数已达上限")

    existing = auth.find_user_by_email(email)
    if req.purpose == "login" and existing is None and not admin_service.is_registration_enabled():
        raise HTTPException(status_code=403, detail="管理员已关闭新用户注册")

    sent = await email_otp.send_otp_email(email, purpose=req.purpose or "login")
    if not sent.get("ok"):
        error = str(sent.get("error") or "邮件发送失败")
        raise HTTPException(status_code=429 if "刚刚" in error else 503, detail=error)

    resp: dict = {"ok": True, "registered": existing is not None}
    if sent.get("dev_code"):
        resp["dev_code"] = sent["dev_code"]
    return resp


@router.post("/email/login")
def email_login(request: Request, req: EmailVerifyReq):
    email = req.email.strip().lower()
    code = req.code.strip()
    if rate_limited(f"email-login:{_client_ip(request)}", 20, 15 * 60_000):
        raise HTTPException(status_code=429, detail="尝试次数过多，请稍后再试")
    if not _EMAIL_RE.match(email) or not code:
        raise HTTPException(status_code=400, detail="请填写正确的邮箱和验证码")

    if not email_otp.verify_otp_email(email, code, purpose="login"):
        raise HTTPException(status_code=401, detail="验证码错误或已过期")

    try:
        uid, username, display_name, is_new = auth.find_or_create_email_user(
            email, allow_register=admin_service.is_registration_enabled()
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    token = auth.create_session(uid)
    return {
        "ok": True,
        "token": token,
        "username": username,
        "display_name": display_name,
        "is_new_user": is_new,
    }


@router.post("/bind/email")
def bind_email(req: EmailVerifyReq, uid: int = Depends(current_user)):
    email = req.email.strip().lower()
    code = req.code.strip()
    if not _EMAIL_RE.match(email) or not code:
        raise HTTPException(status_code=400, detail="请填写正确的邮箱和验证码")
    if not email_otp.verify_otp_email(email, code, purpose="bind"):
        raise HTTPException(status_code=401, detail="验证码错误或已过期")
    try:
        res = auth.bind_email(uid, email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "merged": bool(res.get("merged")), "profile": auth.get_user_profile(uid)}


# ── Linux.do Connect OAuth2 ─────────────────────────────────────────


@router.get("/linuxdo/start")
def linuxdo_start(
    mode: str = "login",
    return_to: str = "/portfolio",
    token: str = "",
):
    if not linuxdo_oauth.linuxdo_configured():
        raise HTTPException(status_code=503, detail="Linux.do 登录尚未配置")
    bind_uid: Optional[int] = None
    if mode == "bind":
        bind_uid = auth.resolve_token(token.strip())
        if bind_uid is None:
            raise HTTPException(status_code=401, detail="请先登录后再绑定 Linux.do")
    url = linuxdo_oauth.create_authorize_url(
        action="bind" if bind_uid else "login",
        bind_user_id=bind_uid,
        return_to=return_to,
    )
    return RedirectResponse(url=url, status_code=302)


@router.get("/linuxdo/callback")
async def linuxdo_callback(
    code: str = "",
    state: str = "",
    error: str = "",
):
    def _fail_redirect(msg: str) -> RedirectResponse:
        qs = urlencode({"error": msg})
        return RedirectResponse(url=f"/auth/callback?{qs}", status_code=302)

    if error:
        return _fail_redirect(f"Linux.do 授权已取消：{error}")
    state_entry = linuxdo_oauth.consume_state(state)
    if state_entry is None or not code:
        return _fail_redirect("授权状态已失效，请重新发起登录")

    try:
        ld_user = await linuxdo_oauth.fetch_linuxdo_user(code)
    except (httpx.TimeoutException, httpx.ConnectError) as exc:
        logger.warning("[linuxdo] 网络连接失败: %s: %s", exc.__class__.__name__, exc)
        return _fail_redirect("服务器无法直连 connect.linux.do，请配置 LINUXDO_API_BASE 中转或 LINUXDO_PROXY 代理")
    except Exception as exc:
        logger.warning("[linuxdo] 换取用户信息失败: %s: %s", exc.__class__.__name__, exc)
        return _fail_redirect("Linux.do 用户信息获取失败，请稍后重试")

    if not ld_user.get("active", True) or ld_user.get("silenced", False):
        return _fail_redirect("该 Linux.do 账号当前处于未激活或禁言状态")

    ld_id = str(ld_user.get("id") or "").strip()
    ld_username = str(ld_user.get("username") or "").strip()
    ld_name = str(ld_user.get("name") or ld_username or "").strip()
    avatar_tpl = str(ld_user.get("avatar_template") or "").strip()
    avatar_url = ""
    if avatar_tpl:
        formatted = avatar_tpl.replace("{size}", "96")
        avatar_url = (
            formatted
            if formatted.startswith("http")
            else f"https://linux.do{formatted}"
        )

    if not ld_id:
        return _fail_redirect("未返回有效的 Linux.do 用户标识")

    extra_qs: dict[str, str] = {}
    if state_entry.get("action") == "bind" and state_entry.get("bind_user_id"):
        uid = int(state_entry["bind_user_id"])
        try:
            res = auth.bind_linuxdo(
                uid,
                ld_id,
                avatar_url=avatar_url,
                linuxdo_username=ld_username,
            )
        except ValueError as exc:
            return _fail_redirect(str(exc))
        uname = auth.get_username(uid) or ld_username
        ticket = linuxdo_oauth.issue_ticket(uid, uname)
        extra_qs["bound"] = "linuxdo"
        if res.get("merged"):
            extra_qs["merged"] = "1"
    else:
        try:
            uid, uname, _, _ = auth.find_or_create_linuxdo_user(
                linuxdo_id=ld_id,
                ld_username=ld_username,
                name=ld_name,
                avatar_url=avatar_url,
                allow_register=admin_service.is_registration_enabled(),
            )
        except PermissionError as exc:
            return _fail_redirect(str(exc))
        ticket = linuxdo_oauth.issue_ticket(uid, uname)

    qs = urlencode({"ticket": ticket, "return_to": state_entry.get("return_to") or "/portfolio", **extra_qs})
    return RedirectResponse(url=f"/auth/callback?{qs}", status_code=302)


@router.post("/oauth/exchange")
def oauth_exchange(req: OAuthExchangeReq):
    entry = linuxdo_oauth.consume_ticket(req.ticket.strip())
    if entry is None:
        raise HTTPException(status_code=401, detail="授权凭据已失效，请重新登录")
    uid = int(entry["user_id"])
    token = auth.create_session(uid)
    profile = auth.get_user_profile(uid) or {}
    return {
        "ok": True,
        "token": token,
        "username": profile.get("username") or entry["username"],
        "display_name": profile.get("display_name") or entry["username"],
    }
