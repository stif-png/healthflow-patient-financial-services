"""Login, logout and "who am I". Every login attempt is audit-logged."""
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials

from security.audit_logging import FAILURE, LOGIN, LOGIN_FAILED, LOGOUT, SUCCESS, USER_LOCKED
from security.authentication import GENERIC_LOGIN_ERROR, User
from security.authorization import permissions_for

from ..dependencies import AppState, _bearer, action_of, client_address, get_current_user, get_state
from ..schemas.api import LoginRequest

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/login")
def login(body: LoginRequest, request: Request, state: AppState = Depends(get_state)):
    result = state.users.authenticate(body.username, body.password)
    source, action = client_address(request), action_of(request)
    user = result.user

    if not result.success:
        # The username is only logged when it belongs to a real user. A typed
        # "username" that matches nobody might be a password typed in the
        # wrong box, so it is never written down.
        state.audit.record(
            LOGIN_FAILED, FAILURE, action,
            user_id=user.user_id if user else None, username=user.username if user else None,
            source=source, details={"reason": result.reason})
        if result.just_locked:
            state.audit.record(
                USER_LOCKED, SUCCESS, action, user_id=user.user_id, username=user.username,
                source=source, details={"reason": "too_many_failed_logins"})
        # Same message for every failure, so it reveals nothing about which part was wrong.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=GENERIC_LOGIN_ERROR)

    token, session = state.sessions.create(user)
    state.audit.record(LOGIN, SUCCESS, action, user_id=user.user_id, username=user.username,
                       source=source, details={"role": user.role})
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": session.expires_at.isoformat(timespec="seconds"),
        "idle_timeout_minutes": int(state.sessions.idle.total_seconds() // 60),
        "user": user.public(),
    }


@router.post("/logout")
def logout(request: Request, user: User = Depends(get_current_user),
           credentials: HTTPAuthorizationCredentials = Depends(_bearer),
           state: AppState = Depends(get_state)):
    state.sessions.revoke(credentials.credentials)
    state.audit.record(LOGOUT, SUCCESS, action_of(request), user_id=user.user_id,
                       username=user.username, source=client_address(request))
    return {"detail": "Logged out."}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    """The logged-in user and their permissions (a UI can use this to choose what to show)."""
    return {**user.public(), "permissions": sorted(permissions_for(user.role))}
