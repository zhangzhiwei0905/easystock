"""短信验证码通道：阿里云号码认证服务（SendSmsVerifyCode / CheckSmsVerifyCode）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import time
from typing import Optional
from urllib.parse import quote

import httpx

import config

logger = logging.getLogger("easystock.sms")

PNS_ENDPOINT = "dypnsapi.aliyuncs.com"
PNS_TEMPLATE_CODE = "100001"
PNS_TEMPLATE_PARAM = '{"code":"##code##","min":"5"}'

OTP_RESEND_MS = 60_000
OTP_TTL_MS = 300_000
OTP_MAX_ATTEMPTS = 5

_LOCAL_LOCK = threading.Lock()
_local_otp: dict[str, dict] = {}
_client: Optional[httpx.AsyncClient] = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=6)
    return _client


def sms_configured() -> bool:
    return bool(
        config.aliyun_pns_key_id()
        and config.aliyun_pns_key_secret()
        and config.aliyun_pns_sign_name()
    )


def _dev_fallback() -> bool:
    return config.otp_dev_allow()


def clear_local_otp() -> None:
    """清空本地开发兜底验证码缓存（测试用）。"""
    with _LOCAL_LOCK:
        _local_otp.clear()


def _pct_encode(s: str) -> str:
    """阿里云 RPC 风格 percentEncode（RFC3986）。"""
    return quote(s, safe="").replace("+", "%20").replace("*", "%2A").replace("%7E", "~")


async def _aliyun_rpc(params: dict[str, str]) -> dict:
    secret = config.aliyun_pns_key_secret()
    sorted_query = "&".join(
        f"{_pct_encode(k)}={_pct_encode(params[k])}" for k in sorted(params)
    )
    string_to_sign = f"POST&{_pct_encode('/')}&{_pct_encode(sorted_query)}"
    signature = base64.b64encode(
        hmac.new(
            f"{secret}&".encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha1,
        ).digest()
    ).decode("utf-8")
    resp = await _get_client().post(
        f"https://{PNS_ENDPOINT}/",
        content=f"{sorted_query}&Signature={_pct_encode(signature)}",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    return resp.json()


def _issue_local_otp(phone: str) -> Optional[str]:
    """本地开发兜底发码：60 秒内重发返回 None，成功返回 6 位验证码。"""
    now = int(time.time() * 1000)
    with _LOCAL_LOCK:
        prev = _local_otp.get(phone)
        if prev and now - prev["sent_at"] < OTP_RESEND_MS:
            return None
        code = f"{100000 + secrets.randbelow(900000)}"
        _local_otp[phone] = {
            "code": code,
            "expires_at": now + OTP_TTL_MS,
            "sent_at": now,
            "attempts": 0,
        }
        return code


def _verify_local_otp(phone: str, code: str) -> bool:
    now = int(time.time() * 1000)
    with _LOCAL_LOCK:
        entry = _local_otp.get(phone)
        if entry is None:
            return False
        if entry["expires_at"] < now or entry["attempts"] >= OTP_MAX_ATTEMPTS:
            _local_otp.pop(phone, None)
            return False
        if not hmac.compare_digest(entry["code"], code.strip()):
            entry["attempts"] += 1
            return False
        _local_otp.pop(phone, None)
        return True


async def send_otp_sms(phone: str) -> dict:
    """发送短信验证码；返回 {ok, dev_code?} 或 {ok: False, error}。"""
    if not sms_configured():
        if _dev_fallback():
            code = _issue_local_otp(phone)
            if code is None:
                return {"ok": False, "error": "刚刚已经发过一条了，60 秒后再点"}
            return {"ok": True, "dev_code": code}
        return {"ok": False, "error": "短信通道未配置（ALIYUN_PNS_*）"}

    params = {
        "AccessKeyId": config.aliyun_pns_key_id(),
        "Action": "SendSmsVerifyCode",
        "Format": "JSON",
        "PhoneNumber": phone,
        "RegionId": "cn-hangzhou",
        "SignatureMethod": "HMAC-SHA1",
        "SignatureNonce": f"{secrets.randbits(128):032x}",
        "SignatureVersion": "1.0",
        "SignName": config.aliyun_pns_sign_name(),
        "TemplateCode": PNS_TEMPLATE_CODE,
        "TemplateParam": PNS_TEMPLATE_PARAM,
        "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "Version": "2017-05-25",
        "CodeLength": "6",
        "CodeType": "1",
        "ValidTime": "300",
        "Interval": "60",
        "DuplicatePolicy": "1",
    }
    if _dev_fallback():
        params["ReturnVerifyCode"] = "true"

    try:
        j = await _aliyun_rpc(params)
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"短信服务暂时不可用：{exc.__class__.__name__}"}

    if j.get("Code") != "OK":
        msg = str(j.get("Message") or j.get("Code") or "发送失败")
        logger.warning(
            "[sms] 发送失败 Code=%s Message=%s Phone=%s****%s",
            j.get("Code"),
            msg,
            phone[:3],
            phone[-4:],
        )
        if (
            j.get("Code") in ("FREQUENCY_FAIL", "BUSINESS_LIMIT_CONTROL")
            or "frequency" in msg.lower()
            or "限制" in msg
        ):
            return {
                "ok": False,
                "error": "发送太频繁了：验证码短信 1 分钟最多 1 条、1 小时 5 条，请稍等再试",
            }
        return {"ok": False, "error": f"短信发送失败：{msg}"}

    model = j.get("Model") or {}
    if _dev_fallback() and isinstance(model, dict) and model.get("VerifyCode"):
        return {"ok": True, "dev_code": str(model["VerifyCode"])}
    return {"ok": True}


async def verify_otp_sms(phone: str, code: str) -> bool:
    """核验短信验证码（真通道走阿里云 CheckSmsVerifyCode，否则本地开发兜底）。"""
    clean_code = (code or "").strip()
    if not clean_code:
        return False
    if not sms_configured():
        return _verify_local_otp(phone, clean_code) if _dev_fallback() else False

    params = {
        "AccessKeyId": config.aliyun_pns_key_id(),
        "Action": "CheckSmsVerifyCode",
        "Format": "JSON",
        "PhoneNumber": phone,
        "RegionId": "cn-hangzhou",
        "SignatureMethod": "HMAC-SHA1",
        "SignatureNonce": f"{secrets.randbits(128):032x}",
        "SignatureVersion": "1.0",
        "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "Version": "2017-05-25",
        "VerifyCode": clean_code,
    }
    try:
        j = await _aliyun_rpc(params)
    except httpx.HTTPError:
        return False
    if j.get("Code") != "OK":
        return False
    model = j.get("Model") or {}
    return isinstance(model, dict) and model.get("VerifyResult") == "PASS"
