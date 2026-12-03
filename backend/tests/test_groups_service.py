import pytest

from services import auth, groups, portfolio


def setup_function():
    portfolio.init_db()
    groups.init_db()
    auth.init_auth_tables()
    auth.ensure_user_id_columns()


def test_groups_isolated_between_users():
    u1 = auth.register("uu1", "secret1")
    u2 = auth.register("uu2", "secret1")
    groups.create_group(u1, "自选")
    assert len(groups.list_groups(u1)) == 1
    assert groups.list_groups(u2) == []


def test_duplicate_name_raises():
    u1 = auth.register("uu1", "secret1")
    groups.create_group(u1, "自选")
    with pytest.raises(ValueError):
        groups.create_group(u1, "自选")


def test_reserved_group_idempotent_and_unlocked_for_edit():
    u1 = auth.register("uu1", "secret1")
    gid = groups.ensure_reserved_group(u1)
    again = groups.ensure_reserved_group(u1)
    assert gid == again
    names = [g["name"] for g in groups.list_groups(u1)]
    assert "明日关注" in names
    groups.rename_group(u1, gid, "新名字")
    assert [g["name"] for g in groups.list_groups(u1)] == ["新名字"]
    groups.delete_group(u1, gid)
    assert groups.list_groups(u1) == []


def test_add_stock_idempotent_and_membership():
    u1 = auth.register("uu1", "secret1")
    gid = groups.create_group(u1, "自选")
    groups.add_stock(u1, gid, "600519", "贵州茅台")
    groups.add_stock(u1, gid, "600519", "贵州茅台")  # 重复加入不报错
    stocks = groups.list_stocks(u1, gid)
    assert len(stocks) == 1
    assert groups.membership(u1, "600519") == [gid]
    groups.remove_stock(u1, gid, "600519")
    assert groups.list_stocks(u1, gid) == []


def test_operate_on_missing_group_raises_lookup_error():
    u1 = auth.register("uu1", "secret1")
    with pytest.raises(LookupError):
        groups.list_stocks(u1, 9999)
    with pytest.raises(LookupError):
        groups.rename_group(u1, 9999, "x")
