import pytest

from services import auth


def setup_function():
    auth.init_auth_tables()


def test_register_returns_user_id_and_login_succeeds():
    uid = auth.register("alice", "secret1")
    assert isinstance(uid, int) and uid > 0
    assert auth.verify_credentials("alice", "secret1") == uid


def test_wrong_password_returns_none():
    auth.register("bob", "secret1")
    assert auth.verify_credentials("bob", "wrong") is None


def test_unknown_user_returns_none():
    assert auth.verify_credentials("ghost", "x") is None


def test_duplicate_username_raises():
    auth.register("carol", "secret1")
    with pytest.raises(ValueError):
        auth.register("carol", "secret2")


@pytest.mark.parametrize("name", ["ab", "x" * 21, "bad name", "bad-name"])
def test_invalid_username_raises(name):
    with pytest.raises(ValueError):
        auth.register(name, "secret1")


def test_short_password_raises():
    with pytest.raises(ValueError):
        auth.register("dave", "123")


def test_get_username():
    uid = auth.register("erin", "secret1")
    assert auth.get_username(uid) == "erin"
    assert auth.get_username(99999) is None
