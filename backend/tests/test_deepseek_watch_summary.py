from services import deepseek


def test_tomorrow_watch_summary_calls_chat_with_facts(monkeypatch):
    captured = {}

    def fake_chat(system, user, **kwargs):
        captured["system"] = system
        captured["user"] = user
        return "## 今日复盘\n内容\n## 关键位置\n内容\n## 明日关注要点\n内容"

    monkeypatch.setattr(deepseek, "_chat", fake_chat)
    result = deepseek.tomorrow_watch_summary("贵州茅台", "600519", "现价=1700 支撑位=1650")
    assert "明日关注要点" in result
    assert "贵州茅台" in captured["user"]
    assert "现价=1700 支撑位=1650" in captured["user"]
