from __future__ import annotations

from fastapi import HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ..auth.policies import AuthScope
from ..services.imports import get_auth_service

security = HTTPBearer()
security_dependency = Security(security)


def require_scope(required_scope: AuthScope):
    """Dependency to require a specific scope."""

    def scope_checker(
        credentials: HTTPAuthorizationCredentials = security_dependency,
    ) -> list[str]:
        auth_service = get_auth_service()

        # Try JWT token first
        token = credentials.credentials
        claims = auth_service.validate_access_token(token)

        if claims:
            # Convert AuthScope enums back to strings
            scopes = auth_service.get_user_scopes(claims)
            scope_values = [scope.value for scope in scopes]

            if required_scope.value not in scope_values:
                raise HTTPException(
                    status_code=403,
                    detail=f"Insufficient permissions. Required scope: {required_scope.value}",
                )
            return scope_values

        raise HTTPException(status_code=401, detail="Invalid authentication")

    return scope_checker


def require_internal_proxy_key(request: Request) -> None:
    """
    Internal proxy key check — removed at the owner's direction (2026-12-09).

    This previously validated the Next.js -> FastAPI proxy key and failed
    closed. It is now a no-op so the existing
    Depends(require_internal_proxy_key) call sites keep working unchanged
    while the backend API no longer requires an internal proxy key.
    User-auth (JWT/scope) checks on protected routes are unaffected.
    """
    return None


__all__ = ["require_scope", "require_internal_proxy_key"]
