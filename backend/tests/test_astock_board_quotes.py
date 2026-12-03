import pytest

from services import astock


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def test_board_quotes_skip_request_without_valid_codes(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("没有合法的板块代码时不应发起请求")

    monkeypatch.setattr(astock, "em_get", fail)
    assert astock.eastmoney_board_quotes([]) == {}
    assert astock.eastmoney_board_quotes(["1234", "", "SH600519"]) == {}


def test_board_quotes_request_all_codes_once_and_map_fields(monkeypatch):
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=15, **kwargs):
        seen["url"] = url
        seen["params"] = params
        return _Response({"data": {"diff": [
            {"f12": "BK1326", "f14": "半导体设备", "f3": -0.18, "f104": 12, "f105": 13,
             "f109": -13.45, "f140": "600520", "f136": 9.98},
            {"f12": "BK1036", "f14": "半导体", "f3": 0.17, "f104": 102, "f105": 83,
             "f109": -10.44, "f140": "600520"},
            {"f14": "没有代码的坏行"},
        ]}})

    monkeypatch.setattr(astock, "em_get", fake_get)
    rows = astock.eastmoney_board_quotes(["BK1326", "BK1036", "BK1326"])
    assert seen["url"].endswith("/api/qt/ulist.np/get")
    assert seen["params"]["secids"] == "90.BK1326,90.BK1036"
    assert set(rows) == {"BK1326", "BK1036"}
    assert rows["BK1326"] == {
        "name": "半导体设备", "change_pct": -0.18, "code": "BK1326", "up_count": 12,
        "down_count": 13, "leader": "600520", "leader_change": 9.98, "change_5d_pct": -13.45,
    }


def test_board_quotes_return_empty_on_failure(monkeypatch):
    monkeypatch.setattr(astock, "em_get", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("down")))
    assert astock.eastmoney_board_quotes(["BK1036"]) == {}


def test_board_quotes_accept_dict_shaped_diff(monkeypatch):
    monkeypatch.setattr(astock, "em_get", lambda *args, **kwargs: _Response(
        {"data": {"diff": {"0": {"f12": "BK1036", "f14": "半导体", "f3": "-", "f104": 0, "f105": 0}}}}
    ))
    rows = astock.eastmoney_board_quotes(["BK1036"])
    assert rows["BK1036"]["name"] == "半导体"
    assert rows["BK1036"]["change_pct"] is None
