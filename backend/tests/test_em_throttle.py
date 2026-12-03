"""em_get 按主机节流的测试。不打网络：EM_SESSION.get 全部 stub。"""
import time

import pytest

from services import astock


@pytest.fixture(autouse=True)
def _reset_throttle():
    astock._em_last_by_host.clear()
    astock._em_last_global = 0.0
    yield


class _Resp:
    status_code = 200

    def json(self):
        return {}


def _install_fake_session(monkeypatch):
    fired = []
    started = time.time()

    def fake_get(url, **kw):
        fired.append(time.time() - started)
        return _Resp()

    monkeypatch.setattr(astock.EM_SESSION, "get", fake_get)
    return fired


def test_same_host_requests_keep_min_interval(monkeypatch):
    fired = _install_fake_session(monkeypatch)
    astock.em_get("https://datacenter-web.eastmoney.com/api/x")
    astock.em_get("https://datacenter-web.eastmoney.com/api/y")
    gap = fired[1] - fired[0]
    assert gap >= astock.EM_MIN_INTERVAL - 0.05


def test_different_hosts_run_in_parallel(monkeypatch):
    """不同主机不互相等满单主机间隔，但仍受全局兜底约束。"""
    fired = _install_fake_session(monkeypatch)
    astock.em_get("https://push2.eastmoney.com/a")
    astock.em_get("https://push2his.eastmoney.com/b")
    gap = fired[1] - fired[0]
    assert gap >= astock.EM_GLOBAL_MIN_INTERVAL - 0.1
    assert gap < astock.EM_MIN_INTERVAL


def test_second_host_request_reuses_global_gate(monkeypatch):
    """同主机第二次请求要等满间隔，即使期间另一个主机占用了全局闸门。"""
    fired = _install_fake_session(monkeypatch)
    astock.em_get("https://push2.eastmoney.com/a")
    astock.em_get("https://push2his.eastmoney.com/b")
    astock.em_get("https://push2.eastmoney.com/c")
    gap = fired[2] - fired[0]
    assert gap >= astock.EM_MIN_INTERVAL - 0.05
