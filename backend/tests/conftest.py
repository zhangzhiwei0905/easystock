import sys
from pathlib import Path

import pytest

# 让测试能 import backend 包内模块（与 uvicorn 运行时一致：cwd=backend）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services import (  # noqa: E402
    admin,
    alerts,
    aliyun_sms,
    astock,
    chat,
    db,
    linuxdo_oauth,
    ratelimit,
)


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """每个测试用独立临时库；并默认关闭盯盘引擎常驻循环
    （需要驱动引擎的测试直接构造 MonitorEngine 注入假时钟）。"""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setenv("ALERTS_MONITOR", "0")
    monkeypatch.setenv("NEWS_MONITOR", "0")
    astock.clear_quote_cache()
    admin.clear_login_attempts()
    ratelimit.clear_rate_limits()
    aliyun_sms.clear_local_otp()
    linuxdo_oauth.clear_oauth_state()
    chat.hub.reset()
    yield
    astock.clear_quote_cache()
    admin.clear_login_attempts()
    ratelimit.clear_rate_limits()
    aliyun_sms.clear_local_otp()
    linuxdo_oauth.clear_oauth_state()
    chat.hub.reset()


@pytest.fixture(autouse=True)
def no_daily_kline_for_intraday_ma(monkeypatch):
    """看板投影会按需取日K算盘中五日线；测试一律视为取不到（退回计划线位），不外呼网络。"""
    monkeypatch.setattr(alerts, "prior_closes", lambda code, today: ())
