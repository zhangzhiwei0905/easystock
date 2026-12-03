"""收盘日报路由测试。目录指向 tmp_path，不打网络。"""
import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from routers import reports as rr
    monkeypatch.setattr(rr, "REPORTS_DIR", tmp_path)
    import main
    with TestClient(main.app) as c:
        yield c


def _write(root, filename, content="<html><body>ok</body></html>"):
    (root / filename).write_text(content, encoding="utf-8")


def test_list_reports_sorted_desc_and_filters_noise(client, tmp_path):
    _write(tmp_path, "2026-10-23-A股收盘日报.html")
    _write(tmp_path, "2026-10-26-A股收盘日报.html")
    _write(tmp_path, "定时任务配置.md")          # 非日报文件，应被忽略
    _write(tmp_path, "2026-10-26-其他.html")      # 命名不符，应被忽略

    resp = client.get("/api/reports")
    assert resp.status_code == 200
    dates = [r["date"] for r in resp.json()["reports"]]
    assert dates == ["2026-10-26", "2026-10-23"]


def test_list_reports_morning_kind_same_day_close_first(client, tmp_path):
    """同一天早报+收盘并存：日期倒序不变，同日内收盘在前，且各带 kind。"""
    _write(tmp_path, "2026-11-05-A股收盘日报.html")
    _write(tmp_path, "2026-11-05-财经早报.html")
    _write(tmp_path, "2026-11-04-财经早报.html")  # 只有早报的日期也应出现

    resp = client.get("/api/reports")
    items = resp.json()["reports"]
    assert [(i["date"], i["kind"]) for i in items] == [
        ("2026-11-05", "close"),
        ("2026-11-05", "morning"),
        ("2026-11-04", "morning"),
    ]


def test_morning_title_from_own_journal(client, tmp_path):
    """早报列表标题取 journal/{date}-morning.json 的结论；无 journal 回退默认。"""
    _write(tmp_path, "2026-11-05-财经早报.html")
    (tmp_path / "journal").mkdir()
    (tmp_path / "journal" / "2026-11-05-morning.json").write_text(
        '{"结论": "隔夜美股新高，央行放量逆回购"}', encoding="utf-8")

    resp = client.get("/api/reports")
    items = resp.json()["reports"]
    assert items[0]["title"].startswith("隔夜美股新高")
    # 早报 journal 不应污染收盘报告的回退标题
    _write(tmp_path, "2026-11-05-A股收盘日报.html")
    resp = client.get("/api/reports")
    close = next(i for i in resp.json()["reports"] if i["kind"] == "close")
    assert close["title"] == "2026-11-05 A股收盘日报"


def test_report_html_morning_and_default_close(client, tmp_path):
    _write(tmp_path, "2026-11-05-A股收盘日报.html", "<html>收盘</html>")
    _write(tmp_path, "2026-11-05-财经早报.html", "<html>早报</html>")

    assert "早报" in client.get("/api/reports/2026-11-05/html?kind=morning").text
    assert "收盘" in client.get("/api/reports/2026-11-05/html").text  # 默认 close
    assert client.get("/api/reports/2026-11-05/html?kind=bogus").status_code == 400
    assert client.get("/api/reports/2026-11-05/html?kind=morning2").status_code == 400


def test_list_reports_missing_dir_returns_empty(client, tmp_path):
    (tmp_path / "gone").mkdir()
    from routers import reports as rr
    rr.REPORTS_DIR = tmp_path / "gone" / "inner"
    resp = client.get("/api/reports")
    assert resp.status_code == 200
    assert resp.json()["reports"] == []


def test_report_html_returns_content(client, tmp_path):
    _write(tmp_path, "2026-10-26-A股收盘日报.html", "<html><title>日报</title></html>")
    resp = client.get("/api/reports/2026-10-26/html")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "日报" in resp.text


def test_report_html_404_and_bad_date(client):
    assert client.get("/api/reports/2026-10-25/html").status_code == 404
    # 非法日期格式与不存在日期一律拒绝，杜绝路径拼接
    assert client.get("/api/reports/../../etc/html").status_code in (400, 404)
    assert client.get("/api/reports/2026-99-99/html").status_code == 400
