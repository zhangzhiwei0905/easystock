import time

from services import auth


def setup_function():
    auth.init_auth_tables()


def test_session_roundtrip():
    uid = auth.register("alice", "secret1")
    token = auth.create_session(uid)
    assert isinstance(token, str) and len(token) > 20
    assert auth.resolve_token(token) == uid


def test_resolve_none_and_unknown():
    assert auth.resolve_token(None) is None
    assert auth.resolve_token("nope") is None


def test_revoke():
    uid = auth.register("bob", "secret1")
    token = auth.create_session(uid)
    auth.revoke_token(token)
    assert auth.resolve_token(token) is None


def test_expired_token_rejected(monkeypatch):
    uid = auth.register("carol", "secret1")
    # 让本次会话立即过期
    monkeypatch.setattr(auth, "_TOKEN_TTL", -1)
    token = auth.create_session(uid)
    assert auth.resolve_token(token) is None
