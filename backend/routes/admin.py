"""Administrator features: audit log, security alerts, users, roles, settings."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status

from security.anomaly_detection import detect
from security.audit_logging import (EVENT_STATUSES, EVENT_TYPES, SETTINGS_CHANGED, SUCCESS,
                                    USER_ROLE_CHANGED, USER_STATUS_CHANGED)
from security.authentication import User
from security.authorization import (MANAGE_ROLES, MANAGE_SETTINGS, MANAGE_USERS, VIEW_AUDIT_LOG,
                                    VIEW_SECURITY_ALERTS, permission_matrix)

from ..dependencies import AppState, action_of, client_address, get_state, require
from ..schemas.api import DetectionSettingsUpdate, RoleUpdate, UserStatusUpdate

router = APIRouter(tags=["administration"])

EventType = Literal[EVENT_TYPES]          # only real event types are accepted as a filter
EventStatus = Literal[EVENT_STATUSES]


@router.get("/audit-logs")
def audit_logs(user_id: int | None = Query(None, ge=1),
               event_type: EventType | None = None,
               event_status: EventStatus | None = None,
               limit: int = Query(200, ge=1, le=5000),
               user: User = Depends(require(VIEW_AUDIT_LOG)),
               state: AppState = Depends(get_state)):
    """The full security audit log, newest first. Read-only: there is no edit or delete route."""
    events = state.audit.events(user_id=user_id, event_type=event_type,
                                event_status=event_status, newest_first=True, limit=limit)
    return {"count": len(events), "events": [e.to_dict() for e in events]}


@router.get("/security/alerts")
def security_alerts(severity: Literal["High", "Medium", "Low"] | None = None,
                    user: User = Depends(require(VIEW_SECURITY_ALERTS)),
                    state: AppState = Depends(get_state)):
    """Suspicious-activity alerts, most severe first. Indicators for review, not proof."""
    users = {u.user_id: u for u in state.users.all()}
    alerts = detect(state.audit.events(), users, state.detection)
    if severity:
        alerts = [a for a in alerts if a.severity == severity]
    return {"count": len(alerts),
            "note": "Alerts are indicators for human review, not proof of malicious activity.",
            "alerts": [a.to_dict() for a in alerts]}


@router.get("/users")
def list_users(user: User = Depends(require(MANAGE_USERS)), state: AppState = Depends(get_state)):
    return {"users": [{**u.public(), "failed_login_attempts": state.users.failed_attempts(u.user_id)}
                      for u in state.users.all()]}


@router.get("/roles")
def roles(user: User = Depends(require(MANAGE_ROLES))):
    """The permission matrix: which role has which permission."""
    return {"permissions": permission_matrix()}


def _target(state: AppState, admin: User, user_id: int) -> User:
    target = state.users.get(user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if target.user_id == admin.user_id:
        # Stops an admin from locking themselves out or removing the last admin by accident.
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="You cannot change your own role or account status.")
    return target


@router.patch("/users/{user_id}/role")
def change_role(body: RoleUpdate, request: Request, user_id: int = Path(ge=1),
                admin: User = Depends(require(MANAGE_ROLES)), state: AppState = Depends(get_state)):
    target = _target(state, admin, user_id)
    updated = state.users.set_role(target.user_id, body.role)
    state.audit.record(USER_ROLE_CHANGED, SUCCESS, action_of(request), user_id=admin.user_id,
                       username=admin.username, source=client_address(request),
                       details={"target_user_id": target.user_id, "previous_role": target.role,
                                "new_role": updated.role})
    return updated.public()


@router.patch("/users/{user_id}/status")
def change_user_status(body: UserStatusUpdate, request: Request, user_id: int = Path(ge=1),
                       admin: User = Depends(require(MANAGE_USERS)),
                       state: AppState = Depends(get_state)):
    """Disable a user (ends their sessions) or set them active again (also unlocks)."""
    target = _target(state, admin, user_id)
    updated = state.users.set_status(target.user_id, body.account_status)
    if not updated.is_active:
        state.sessions.revoke_user(target.user_id)
    state.audit.record(USER_STATUS_CHANGED, SUCCESS, action_of(request), user_id=admin.user_id,
                       username=admin.username, source=client_address(request),
                       details={"target_user_id": target.user_id,
                                "previous_status": target.account_status,
                                "new_status": updated.account_status})
    return updated.public()


@router.get("/settings/detection")
def get_detection_settings(admin: User = Depends(require(MANAGE_SETTINGS)),
                           state: AppState = Depends(get_state)):
    return state.detection.to_dict()


@router.put("/settings/detection")
def update_detection_settings(body: DetectionSettingsUpdate, request: Request,
                              admin: User = Depends(require(MANAGE_SETTINGS)),
                              state: AppState = Depends(get_state)):
    changes = body.model_dump(exclude_none=True)
    try:
        new = state.detection.updated(changes)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))
    for key, value in changes.items():
        state.audit.record(SETTINGS_CHANGED, SUCCESS, action_of(request), user_id=admin.user_id,
                           username=admin.username, source=client_address(request),
                           details={"setting": key,
                                    "previous_value": getattr(state.detection, key),
                                    "new_value": value})
    state.detection = new
    return new.to_dict()
