"""Supabase-issued JWT verification for the Ayah Assistant backend.

The web frontend signs users in with Supabase Auth and sends the Supabase
access token to this backend. Those tokens are not app-issued JWTs and not
license keys, so every auth boundary (licensing middleware, route
dependencies) must verify them against Supabase itself:

- ES256/RS256 tokens verify against the project JWKS endpoint.
- HS256 tokens verify against SUPABASE_JWT_SECRET when configured.
- Otherwise the token is validated against the Supabase Auth API
  (GET /auth/v1/user), cached until the token expires.
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Dict, Optional

import jwt
from jwt import PyJWKClient, PyJWTError

_cache: Dict[str, tuple] = {}
_CACHE_MAX = 1024
_jwks_client: Optional[PyJWKClient] = None
_jwks_url: Optional[str] = None


def _clean_env(name: str) -> Optional[str]:
    value = (os.getenv(name) or "").strip()
    return value or None


def _supabase_url() -> str:
    return (_clean_env("SUPABASE_URL") or _clean_env("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")


def _anon_key() -> Optional[str]:
    return (
        _clean_env("SUPABASE_ANON_KEY")
        or _clean_env("NEXT_PUBLIC_SUPABASE_ANON_KEY")
        or _clean_env("SUPABASE_PUBLISHABLE_KEY")
        or _clean_env("NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY")
    )


def _get_jwks_client(url: str) -> PyJWKClient:
    global _jwks_client, _jwks_url
    jwks_url = f"{url}/auth/v1/.well-known/jwks.json"
    if _jwks_client is None or _jwks_url != jwks_url:
        _jwks_client = PyJWKClient(jwks_url, cache_keys=True, lifespan=3600, timeout=10)
        _jwks_url = jwks_url
    return _jwks_client


def _normalize(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    sub = payload.get("sub")
    if not sub:
        return None
    metadata = payload.get("user_metadata") or {}
    return {
        "sub": str(sub),
        "email": payload.get("email"),
        "name": metadata.get("name") or metadata.get("full_name"),
        "role": "user",
        "type": "access",
        "exp": payload.get("exp"),
        "auth_provider": "supabase",
        "email_verified": bool(
            payload.get("email_confirmed_at") or payload.get("email_verified")
        ),
        "user_metadata": metadata,
    }


def _verify_via_auth_api(token: str, url: str) -> Optional[Dict[str, Any]]:
    anon = _anon_key()
    if not anon:
        return None
    key = hashlib.sha256(token.encode()).hexdigest()
    cached = _cache.get(key)
    if cached and cached[1] > time.time():
        return cached[0]
    try:
        import httpx

        resp = httpx.get(
            f"{url}/auth/v1/user",
            headers={"Authorization": f"Bearer {token}", "apikey": anon},
            timeout=5.0,
        )
        if resp.status_code != 200:
            return None
        user = resp.json()
        unverified = jwt.decode(token, options={"verify_signature": False})
        claims = _normalize(
            {
                "sub": user.get("id") or unverified.get("sub"),
                "email": user.get("email") or unverified.get("email"),
                "email_confirmed_at": user.get("email_confirmed_at"),
                "user_metadata": user.get("user_metadata") or {},
                "exp": unverified.get("exp"),
            }
        )
        if claims is None:
            return None
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = (claims, float(unverified.get("exp") or time.time() + 300))
        return claims
    except Exception:
        return None


def verify_supabase_token(token: str) -> Optional[Dict[str, Any]]:
    """Return normalized claims for a valid Supabase access token, else None."""
    url = _supabase_url()
    if not url or not token or token.count(".") != 2:
        return None
    try:
        header = jwt.get_unverified_header(token)
        unverified = jwt.decode(token, options={"verify_signature": False})
    except PyJWTError:
        return None
    # Only Supabase-issued tokens: issuer must be this project's auth server.
    if unverified.get("iss") != f"{url}/auth/v1":
        return None
    alg = header.get("alg", "")
    try:
        if alg in ("ES256", "RS256"):
            signing_key = _get_jwks_client(url).get_signing_key_from_jwt(token)
            payload = jwt.decode(
                token,
                signing_key.key,
                algorithms=[alg],
                audience="authenticated",
                issuer=f"{url}/auth/v1",
            )
            return _normalize(payload)
        if alg == "HS256":
            secret = _clean_env("SUPABASE_JWT_SECRET")
            if secret:
                payload = jwt.decode(
                    token,
                    secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                    issuer=f"{url}/auth/v1",
                )
                return _normalize(payload)
    except PyJWTError:
        return None
    except Exception:
        # JWKS fetch failure etc.: fall through to the Auth API check.
        pass
    return _verify_via_auth_api(token, url)
