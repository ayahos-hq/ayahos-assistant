"""Supabase JWTs from the web frontend must authenticate against the backend.

Regression: licensing middleware treated Supabase tokens as license keys and
rejected them with INVALID_LICENSE, and /auth/me only accepted app JWTs.
"""

import time
import uuid

import jwt
import pytest

from backend.auth import supabase_tokens

SUPA_URL = "https://pygtftsbbfgqaxfcgxgt.supabase.co"
SECRET = "test-supabase-jwt-secret-at-least-32-chars"


@pytest.fixture(autouse=True)
def supabase_env(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", SUPA_URL)
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-test-key")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("JWT_SECRET_KEY", "app-secret-key-that-is-long-enough-1234")
    supabase_tokens._cache.clear()
    yield
    supabase_tokens._cache.clear()


def make_token(**overrides):
    payload = {
        "sub": str(uuid.uuid4()),
        "email": "live-auth-smoke@ayahos.dev",
        "aud": "authenticated",
        "iss": f"{SUPA_URL}/auth/v1",
        "exp": int(time.time()) + 3600,
        "user_metadata": {"name": "Live Auth Smoke"},
    }
    payload.update(overrides)
    return jwt.encode(payload, SECRET, algorithm="HS256")


def test_valid_supabase_token_verifies():
    claims = supabase_tokens.verify_supabase_token(make_token())
    assert claims is not None
    assert claims["auth_provider"] == "supabase"
    assert claims["type"] == "access"
    assert claims["email"] == "live-auth-smoke@ayahos.dev"
    assert claims["name"] == "Live Auth Smoke"


def test_wrong_issuer_rejected():
    token = make_token(iss="https://dhxoowakvmobjxsffpst.supabase.co/auth/v1")
    assert supabase_tokens.verify_supabase_token(token) is None


def test_wrong_secret_rejected(monkeypatch):
    monkeypatch.delenv("SUPABASE_ANON_KEY")
    token = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "aud": "authenticated",
            "iss": f"{SUPA_URL}/auth/v1",
            "exp": int(time.time()) + 3600,
        },
        "a-different-secret-that-is-long-enough",
        algorithm="HS256",
    )
    assert supabase_tokens.verify_supabase_token(token) is None


def test_expired_token_rejected():
    token = make_token(exp=int(time.time()) - 60)
    assert supabase_tokens.verify_supabase_token(token) is None


def test_non_jwt_rejected():
    assert supabase_tokens.verify_supabase_token("license-key-123") is None


def test_auth_service_accepts_supabase_token():
    from backend.auth_service import JWTAuthService

    service = JWTAuthService.__new__(JWTAuthService)
    service.secret_key = "app-secret-key-that-is-long-enough-1234"
    service.algorithm = "HS256"
    claims = service.validate_access_token(make_token())
    assert claims is not None
    assert claims["auth_provider"] == "supabase"
    assert claims["scopes"]


def test_resolve_user_provisions_supabase_user():
    from backend.auth_service import JWTAuthService

    service = JWTAuthService.__new__(JWTAuthService)
    user_id = uuid.uuid4()
    claims = {
        "sub": str(user_id),
        "email": "live-auth-smoke@ayahos.dev",
        "name": "Live Auth Smoke",
        "auth_provider": "supabase",
    }

    class FakeQuery:
        def __init__(self, result):
            self._result = result

        def filter(self, *args):
            return self

        def first(self):
            return self._result

    class FakeDb:
        def __init__(self):
            self.added = None
            self.committed = False

        def query(self, model):
            return FakeQuery(None)

        def add(self, obj):
            self.added = obj

        def commit(self):
            self.committed = True

        def refresh(self, obj):
            pass

    db = FakeDb()
    user = service.resolve_user(db, claims)
    assert user is not None
    assert user.id == user_id
    assert user.email == "live-auth-smoke@ayahos.dev"
    assert db.committed
