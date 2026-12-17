"""Shared state and the two security checks every protected route uses.

FastAPI "dependencies" are functions that run before a route. A route that
declares `user = Depends(require(VIEW_ACCOUNTS))` only runs if:

1. get_current_user finds a valid, unexpired session token in the
   `Authorization: Bearer <token>` header and the user is still active.
   Otherwise: HTTP 401 Unauthorized ("we don't know who you are").
2. The user's role has the permission. Otherwise the attempt is written to the
   audit log and the answer is HTTP 403 Forbidden ("we know who you are, and
   you may not do this").

Because the check lives in the route's signature, a route cannot forget to
run it halfway through, and tests/test_api.py checks every route.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from security.anomaly_detection import DetectionSettings
from security.audit_logging import DENIED, PERMISSION_DENIED, AuditLog
from security.authentication import SessionStore, User, UserStore
from security.authorization import has_permission

from .services.account_service import AccountService


@dataclass
class AppState:
    users: UserStore
    sessions: SessionStore
    audit: AuditLog
    accounts: AccountService
    detection: DetectionSettings = field(default_factory=DetectionSettings)
    clock: Callable[[], datetime] = datetime.now


def get_state(request: Request) -> AppState:
    return request.app.state.healthflow


def client_address(request: Request) -> str | None:
    return request.client.host if request.client else None


def action_of(request: Request) -> str:
    """'GET /accounts/HF-1001' (path only; query strings may hold search terms)."""
    return f"{request.method} {request.url.path}"


# auto_error=False lets us return our own 401 message instead of FastAPI's.
_bearer = HTTPBearer(auto_error=False)

_UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated. Log in at POST /auth/login and send the token as "
           "'Authorization: Bearer <token>'.",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
                     state: AppState = Depends(get_state)) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _UNAUTHORIZED
    session = state.sessions.resolve(credentials.credentials)
    if session is None:
        raise _UNAUTHORIZED
    # Read the user fresh on every request, so a role change or a disabled
    # account takes effect immediately, not at the next login.
    user = state.users.get(session.user_id)
    if user is None or not user.is_active:
        state.sessions.revoke(credentials.credentials)
        raise _UNAUTHORIZED
    return user


def require(permission: str):
    """Build a dependency that allows only roles with `permission`."""

    def checker(request: Request, user: User = Depends(get_current_user),
                state: AppState = Depends(get_state)) -> User:
        if not has_permission(user.role, permission):
            account_id = request.path_params.get("account_id")
            state.audit.record(
                PERMISSION_DENIED, DENIED, action_of(request),
                user_id=user.user_id, username=user.username,
                account_id=account_id if account_id and state.accounts.exists(account_id) else None,
                source=client_address(request),
                details={"required_permission": permission, "role": user.role})
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail=f"Your role ({user.role}) does not allow this action.")
        return user

    return checker
