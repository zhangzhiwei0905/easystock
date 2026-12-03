from services import deepseek


def test_expand_board_keywords_parses_json_array(monkeypatch):
    monkeypatch.setattr(deepseek, "_chat", lambda *a, **k: '["光模块", "CPO", "硅光"]')
    result = deepseek.expand_board_keywords("光通信")
    assert result == ["光模块", "CPO", "硅光"]


def test_expand_board_keywords_strips_code_fence(monkeypatch):
    monkeypatch.setattr(deepseek, "_chat", lambda *a, **k: '```json\n["光模块"]\n```')
    result = deepseek.expand_board_keywords("光通信")
    assert result == ["光模块"]


def test_expand_board_keywords_returns_empty_on_bad_json(monkeypatch):
    monkeypatch.setattr(deepseek, "_chat", lambda *a, **k: "这不是JSON")
    assert deepseek.expand_board_keywords("光通信") == []
