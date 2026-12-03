from services import deepseek


def test_recommend_stocks_parses_json_array(monkeypatch):
    monkeypatch.setattr(
        deepseek, "_chat",
        lambda *a, **k: '[{"code": "600519", "name": "贵州茅台"}, '
                        '{"code": "sh688981", "name": "中芯国际"}]')
    result = deepseek.recommend_stocks_for_theme("白酒")
    assert result == [{"code": "600519", "name": "贵州茅台"},
                       {"code": "688981", "name": "中芯国际"}]


def test_recommend_stocks_strips_code_fence(monkeypatch):
    monkeypatch.setattr(
        deepseek, "_chat",
        lambda *a, **k: '```json\n[{"code": "600519", "name": "贵州茅台"}]\n```')
    result = deepseek.recommend_stocks_for_theme("白酒")
    assert result == [{"code": "600519", "name": "贵州茅台"}]


def test_recommend_stocks_drops_malformed_entries(monkeypatch):
    monkeypatch.setattr(
        deepseek, "_chat",
        lambda *a, **k: '[{"code": "600519", "name": "贵州茅台"}, '
                        '{"code": "abc", "name": "缺代码"}, '
                        '{"name": "没代码字段"}, '
                        '"not a dict"]')
    result = deepseek.recommend_stocks_for_theme("白酒")
    assert result == [{"code": "600519", "name": "贵州茅台"}]


def test_recommend_stocks_returns_empty_on_bad_json(monkeypatch):
    monkeypatch.setattr(deepseek, "_chat", lambda *a, **k: "这不是JSON")
    assert deepseek.recommend_stocks_for_theme("白酒") == []


def test_recommend_stocks_caps_at_ten(monkeypatch):
    items = [{"code": f"{600000 + i}", "name": f"股票{i}"} for i in range(15)]
    import json
    monkeypatch.setattr(deepseek, "_chat", lambda *a, **k: json.dumps(items))
    result = deepseek.recommend_stocks_for_theme("白酒")
    assert len(result) == 10
