from services import auth, portfolio, watch_analysis as wa


def setup_function():
    portfolio.init_db()
    wa.init_db()
    auth.init_auth_tables()
    auth.ensure_user_id_columns()


def test_save_and_get_analysis():
    u1 = auth.register("uu1", "secret1")
    assert wa.get_analysis(u1, "600519") is None
    wa.save_analysis(u1, "600519", "facts v1", "analysis v1")
    result = wa.get_analysis(u1, "600519")
    assert result["analysis"] == "analysis v1"


def test_save_analysis_overwrites_previous():
    u1 = auth.register("uu1", "secret1")
    wa.save_analysis(u1, "600519", "facts v1", "analysis v1")
    wa.save_analysis(u1, "600519", "facts v2", "analysis v2")
    result = wa.get_analysis(u1, "600519")
    assert result["analysis"] == "analysis v2"


def test_get_all_for_user_scoped():
    u1 = auth.register("uu1", "secret1")
    u2 = auth.register("uu2", "secret1")
    wa.save_analysis(u1, "600519", "f", "a1")
    wa.save_analysis(u2, "000725", "f", "a2")
    all_u1 = wa.get_all_for_user(u1)
    assert set(all_u1.keys()) == {"600519"}
