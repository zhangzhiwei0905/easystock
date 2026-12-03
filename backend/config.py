"""集中读取环境变量配置。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# 加载 backend/.env
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env")

DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")

# ElevenLabs Conversational AI（右下角 AI 金融助手）。API Key 仅放后端，
# 对话由后端经 Chat API 代理，浏览器不直连 ElevenLabs（见 services/elevenlabs.py）。
ELEVENLABS_API_KEY: str = os.getenv("ELEVENLABS_API_KEY", "")
ELEVENLABS_AGENT_ID: str = os.getenv("ELEVENLABS_AGENT_ID", "")
ELEVENLABS_API_BASE: str = os.getenv("ELEVENLABS_API_BASE", "https://api.elevenlabs.io")
# 播报用的 TTS 模型（音色动态读 Agent 控制台配置）。v4_turbo 半价低延迟；
# 备选：eleven_v4（更拟真，贵一倍）/ eleven_turbo_v2_5（最快）。
ELEVENLABS_TTS_MODEL: str = os.getenv("ELEVENLABS_TTS_MODEL", "eleven_v4_turbo")

# 仅用于首次迁移：把历史无归属持仓播种给 admin 账号；迁移后不再参与鉴权。
PORTFOLIO_PASSWORD: str = os.getenv("PORTFOLIO_PASSWORD", "")

CORS_ORIGINS: list[str] = [
    o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()
]

# SQLite 路径
DB_PATH: Path = _BASE_DIR / "astock.db"

# 收盘日报目录（A股收盘日报 HTML 存放目录；生产服务器可用 REPORTS_DIR 环境变量覆盖）
REPORTS_DIR: Path = Path(os.getenv(
    "REPORTS_DIR", str((_BASE_DIR.parent / "A股日报").resolve())))

# 缓存 TTL（秒）
TTL_REALTIME = 10        # 实时报价 / 分钟资金流
TTL_ALERTS = 5           # 盯盘规则页报价（独立于全局实时行情缓存）
TTL_LEADERS = 4          # 板块龙头页报价（前端 5s 轮询，缓存略短保证每次都新）
TTL_BOARD = 30           # 行业涨幅榜（前端 60s 轮询，缓存比轮询短以保证刷到新数据）
TTL_INTRADAY = 120       # 盘中类（板块/资金流日线）
TTL_NEWS = 45            # 实时快讯（前端 60s 轮询，缓存略短保证刷到新快讯）
TTL_NEWS_DIGEST = 1800   # AI 快讯要闻速览缓存（30 分钟）
TTL_SLOW = 3600          # 财报 / 研报 / 公告 / 解禁 / 分红
TTL_AI = 86400           # AI 产业链讲解（同一板块一天复用）


# 盯盘推送（Bark，iOS）：BARK_KEY 为空 = 推送静默禁用（事件照落库不外呼）；
# APP_BASE_URL 用于推送点击跳转（如 https://your.domain），空 = 推送不带跳转链接。
BARK_KEY: str = os.getenv("BARK_KEY", "").strip()
APP_BASE_URL: str = os.getenv("APP_BASE_URL", "").rstrip("/")


def alerts_monitor_enabled() -> bool:
    """盯盘引擎开关：置 ALERTS_MONITOR=0 关闭常驻循环（测试环境用）。

    运行时读 env 而非 import 期固化，保证 conftest 的 setenv 对 startup 生效。
    """
    return os.getenv("ALERTS_MONITOR", "1") != "0"


def news_monitor_enabled() -> bool:
    """持仓快讯推送巡检开关：置 NEWS_MONITOR=0 关闭常驻循环（测试环境用）。"""
    return os.getenv("NEWS_MONITOR", "1") != "0"


def admin_password_env() -> str:
    """管理员初始密码（运行时读 env，便于测试覆盖；未配置且库中未改密时禁止登录）。"""
    return os.getenv("ADMIN_PASSWORD", "").strip()


def app_base_url() -> str:
    """站点根地址（用于 OAuth 回调与推送跳转兜底）。"""
    return os.getenv("APP_BASE_URL", "").strip().rstrip("/") or "http://localhost:8000"


def otp_dev_allow() -> bool:
    """本地/测试开发验证码回退开关：OTP_DEV_ALLOW=1 时允许本地生成并返回 dev_code。"""
    return os.getenv("OTP_DEV_ALLOW", "").strip() == "1"


def aliyun_pns_key_id() -> str:
    return os.getenv("ALIYUN_PNS_KEY_ID", "").strip()


def aliyun_pns_key_secret() -> str:
    return os.getenv("ALIYUN_PNS_KEY_SECRET", "").strip()


def aliyun_pns_sign_name() -> str:
    return os.getenv("ALIYUN_PNS_SIGN_NAME", "").strip()


def smtp_user() -> str:
    return os.getenv("SMTP_USER", "").strip()


def smtp_password() -> str:
    return os.getenv("SMTP_PASSWORD", "").strip()


def smtp_host() -> str:
    explicit = os.getenv("SMTP_HOST", "").strip()
    if explicit:
        return explicit
    user = smtp_user().lower()
    if user.endswith("@163.com"):
        return "smtp.163.com"
    if user.endswith("@126.com"):
        return "smtp.126.com"
    if user.endswith("@qq.com"):
        return "smtp.qq.com"
    if user.endswith("@gmail.com"):
        return "smtp.gmail.com"
    return ""


def smtp_port() -> int:
    raw = os.getenv("SMTP_PORT", "").strip()
    if raw.isdigit():
        return int(raw)
    return 465


def smtp_use_ssl() -> bool:
    raw = os.getenv("SMTP_USE_SSL", "").strip()
    if raw:
        return raw != "0"
    return smtp_port() == 465


def smtp_from_name() -> str:
    return os.getenv("SMTP_FROM_NAME", "").strip() or "EasyStock"


def linuxdo_client_id() -> str:
    return os.getenv("LINUXDO_CLIENT_ID", "").strip()


def linuxdo_client_secret() -> str:
    return os.getenv("LINUXDO_CLIENT_SECRET", "").strip()


def linuxdo_redirect_uri() -> str:
    return os.getenv("LINUXDO_REDIRECT_URI", "").strip() or f"{app_base_url()}/api/auth/linuxdo/callback"


def linuxdo_api_base() -> str:
    """服务端换取 token 与用户信息的基址（支持 Cloudflare Worker 等中转域名）。"""
    return os.getenv("LINUXDO_API_BASE", "").strip().rstrip("/") or "https://connect.linux.do"


def linuxdo_proxy() -> str:
    """服务端请求 Linux.do 的可选 HTTP/HTTPS 代理地址。"""
    return os.getenv("LINUXDO_PROXY", "").strip()


def password_login_enabled() -> bool:
    """是否允许账号密码登录与注册，默认开启，设置 PASSWORD_LOGIN_ENABLED=0 可关闭。"""
    return os.getenv("PASSWORD_LOGIN_ENABLED", "1").strip() != "0"
