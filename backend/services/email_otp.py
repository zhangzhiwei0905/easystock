"""邮箱验证码服务 — 基于标准库 smtplib（适配 163 / Gmail / QQ 等 SMTP）与 SQLite 一次性 OTP。"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import smtplib
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import config
from services.db import get_conn

logger = logging.getLogger("easystock.email")

OTP_RESEND_SEC = 60
OTP_TTL_SEC = 300
OTP_MAX_ATTEMPTS = 5


def email_configured() -> bool:
    return bool(config.smtp_host() and config.smtp_user() and config.smtp_password())


def init_email_otp_table() -> None:
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS email_otps (
                email TEXT NOT NULL,
                purpose TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                expires_at REAL NOT NULL,
                sent_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (email, purpose)
            )"""
        )


def _hash_code(code: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()


def build_otp_message(
    to_email: str,
    code: str,
    purpose: str,
    from_user: str,
    from_name: str = "EasyStock",
) -> EmailMessage:
    """构造符合 RFC 5322 规范的验证码邮件（含 Date / Message-ID，提升跨服务商送达率）。"""
    action_label = "绑定邮箱" if purpose == "bind" else "登录 / 注册"
    domain = from_user.split("@", 1)[1].strip() if "@" in from_user else "easystock.local"

    msg = EmailMessage()
    msg["Subject"] = f"EasyStock 邮箱验证码：{code}"
    msg["From"] = formataddr((from_name or "EasyStock", from_user))
    msg["To"] = to_email
    msg["Reply-To"] = from_user
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=domain)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(
        f"你正在 {action_label} EasyStock，本次验证码为：{code}\n"
        f"验证码 5 分钟内有效，请勿泄露给他人。如非本人操作请忽略本邮件。"
    )
    msg.add_alternative(
        f"""
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', sans-serif; max-width: 480px; margin: 0 auto; padding: 24px; border: 1px solid #e0e0df; border-radius: 10px; color: #201f20; background: #ffffff;">
          <div style="font-size: 16px; font-weight: 600; margin-bottom: 8px;">EasyStock 邮箱验证</div>
          <p style="font-size: 13px; color: #494949; margin: 0 0 18px;">你正在进行「{action_label}」操作，请在 5 分钟内输入下方 6 位验证码：</p>
          <div style="font-family: ui-monospace, monospace; font-size: 28px; font-weight: 700; letter-spacing: 6px; padding: 14px 18px; border-radius: 8px; background: #f7f6f6; border: 1px solid #e0e0df; text-align: center; color: #141314;">{code}</div>
          <p style="font-size: 12px; color: #606060; margin: 18px 0 0;">如非本人操作，请直接忽略此邮件，无需回复。</p>
        </div>
        """,
        subtype="html",
    )
    return msg


def _send_smtp_email(to_email: str, code: str, purpose: str) -> None:
    host = config.smtp_host()
    port = config.smtp_port()
    user = config.smtp_user()
    password = config.smtp_password()
    from_name = config.smtp_from_name() or "EasyStock"
    use_ssl = config.smtp_use_ssl()

    msg = build_otp_message(
        to_email=to_email,
        code=code,
        purpose=purpose,
        from_user=user,
        from_name=from_name,
    )

    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=12) as server:
            server.login(user, password)
            refused = server.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            server.starttls()
            server.login(user, password)
            refused = server.send_message(msg)

    if refused:
        raise RuntimeError(f"SMTP 拒收: {refused}")
    logger.info("[email] 验证码邮件已投递至 %s (via %s)", to_email, host)


async def send_otp_email(email: str, purpose: str = "login") -> dict:
    """发送邮箱验证码；返回 {ok, dev_code?} 或 {ok: False, error}。"""
    norm_email = (email or "").strip().lower()
    if not email_configured() and not config.otp_dev_allow():
        return {"ok": False, "error": "邮箱通道尚未配置（请先设置 SMTP_* 环境变量）"}

    init_email_otp_table()
    now = time.time()
    with get_conn() as conn:
        prev = conn.execute(
            "SELECT sent_at FROM email_otps WHERE email=? AND purpose=?",
            (norm_email, purpose),
        ).fetchone()
        if prev and now - float(prev["sent_at"]) < OTP_RESEND_SEC:
            return {"ok": False, "error": "刚刚已经发送过验证码了，请 60 秒后再试"}

        code = f"{100000 + secrets.randbelow(900000)}"
        salt = secrets.token_hex(8)
        code_hash = _hash_code(code, salt)
        conn.execute(
            """INSERT INTO email_otps (email, purpose, code_hash, salt, expires_at, sent_at, attempts)
               VALUES (?, ?, ?, ?, ?, ?, 0)
               ON CONFLICT(email, purpose) DO UPDATE SET
                 code_hash=excluded.code_hash,
                 salt=excluded.salt,
                 expires_at=excluded.expires_at,
                 sent_at=excluded.sent_at,
                 attempts=0""",
            (norm_email, purpose, code_hash, salt, now + OTP_TTL_SEC, now),
        )

    if email_configured():
        try:
            await asyncio.to_thread(_send_smtp_email, norm_email, code, purpose)
        except Exception as exc:
            logger.warning("[email] SMTP 发送失败: %s: %s", exc.__class__.__name__, exc)
            with get_conn() as conn:
                conn.execute(
                    "DELETE FROM email_otps WHERE email=? AND purpose=?",
                    (norm_email, purpose),
                )
            return {"ok": False, "error": f"邮件发送失败，请检查 SMTP 配置：{exc.__class__.__name__}"}
        return {"ok": True}

    return {"ok": True, "dev_code": code}


def verify_otp_email(email: str, code: str, purpose: str = "login") -> bool:
    """核验邮箱验证码（一次性使用，连续错误 5 次自动作废）。"""
    norm_email = (email or "").strip().lower()
    clean_code = (code or "").strip()
    if not norm_email or not clean_code:
        return False

    init_email_otp_table()
    now = time.time()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT code_hash, salt, expires_at, attempts FROM email_otps WHERE email=? AND purpose=?",
            (norm_email, purpose),
        ).fetchone()
        if row is None:
            return False
        if now > float(row["expires_at"]) or int(row["attempts"]) >= OTP_MAX_ATTEMPTS:
            conn.execute(
                "DELETE FROM email_otps WHERE email=? AND purpose=?",
                (norm_email, purpose),
            )
            return False

        expected = _hash_code(clean_code, str(row["salt"]))
        if not hmac.compare_digest(expected, str(row["code_hash"])):
            next_attempts = int(row["attempts"]) + 1
            if next_attempts >= OTP_MAX_ATTEMPTS:
                conn.execute(
                    "DELETE FROM email_otps WHERE email=? AND purpose=?",
                    (norm_email, purpose),
                )
            else:
                conn.execute(
                    "UPDATE email_otps SET attempts=? WHERE email=? AND purpose=?",
                    (next_attempts, norm_email, purpose),
                )
            return False

        conn.execute(
            "DELETE FROM email_otps WHERE email=? AND purpose=?",
            (norm_email, purpose),
        )
        return True
