from services import db


def test_get_conn_uses_overridden_path(tmp_path, monkeypatch):
    target = tmp_path / "smoke.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    conn = db.get_conn()
    conn.execute("CREATE TABLE t(x INTEGER)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    assert conn.execute("SELECT x FROM t").fetchone()["x"] == 1
    conn.close()
    assert target.exists()
