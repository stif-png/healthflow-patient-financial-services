"""Patient accounts: list, open, update status. Employees and supervisors only."""
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status

from security.audit_logging import (ACCOUNT_LIST_VIEWED, ACCOUNT_UPDATED, ACCOUNT_VIEWED,
                                    FAILURE, SUCCESS)
from security.authentication import User
from security.authorization import UPDATE_ACCOUNT_STATUS, VIEW_ACCOUNTS

from ..dependencies import AppState, action_of, client_address, get_state, require
from ..schemas.api import ACCOUNT_ID_PATTERN, AccountStatus, RiskLevel, StatusUpdate
from ..services.account_service import AccountNotFound, InvalidTransition

router = APIRouter(prefix="/accounts", tags=["patient accounts"])

AccountId = Path(pattern=ACCOUNT_ID_PATTERN, max_length=10,
                 description="Synthetic account identifier, e.g. HF-1001")


@router.get("")
def list_accounts(request: Request,
                  risk_level: RiskLevel | None = None,
                  account_status: AccountStatus | None = None,
                  needs_review: bool | None = None,
                  limit: int = Query(50, ge=1, le=200),
                  offset: int = Query(0, ge=0, le=100_000),
                  user: User = Depends(require(VIEW_ACCOUNTS)),
                  state: AppState = Depends(get_state)):
    """Accounts sorted by priority score. Summaries only, no patient names."""
    rows = state.accounts.summaries(risk_level, account_status, needs_review, limit, offset)
    filters = ", ".join(f"{k}={v}" for k, v in (("risk_level", risk_level),
                        ("account_status", account_status), ("needs_review", needs_review))
                        if v is not None)
    state.audit.record(ACCOUNT_LIST_VIEWED, SUCCESS, action_of(request), user_id=user.user_id,
                       username=user.username, source=client_address(request),
                       details={"record_count": len(rows), "filters": filters})
    return {"count": len(rows), "offset": offset, "accounts": rows}


@router.get("/{account_id}")
def get_account(request: Request, account_id: str = AccountId,
                user: User = Depends(require(VIEW_ACCOUNTS)),
                state: AppState = Depends(get_state)):
    """The account detail view: patient, insurance (masked), issues, risk, history."""
    try:
        detail = state.accounts.detail(account_id)
    except AccountNotFound:
        state.audit.record(ACCOUNT_VIEWED, FAILURE, action_of(request), user_id=user.user_id,
                           username=user.username, source=client_address(request),
                           details={"reason": "not_found"})
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    state.audit.record(ACCOUNT_VIEWED, SUCCESS, action_of(request), user_id=user.user_id,
                       username=user.username, account_id=account_id,
                       source=client_address(request))
    return detail


@router.patch("/{account_id}/status")
def update_status(body: StatusUpdate, request: Request, account_id: str = AccountId,
                  user: User = Depends(require(UPDATE_ACCOUNT_STATUS)),
                  state: AppState = Depends(get_state)):
    """Move an account through the review workflow. Resolving or closing needs notes."""
    known = state.accounts.exists(account_id)
    try:
        entry = state.accounts.update_status(account_id, body.new_status, body.notes,
                                             user.user_id, user.username, state.clock())
    except AccountNotFound:
        state.audit.record(ACCOUNT_UPDATED, FAILURE, action_of(request), user_id=user.user_id,
                           username=user.username, source=client_address(request),
                           details={"reason": "not_found"})
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    except InvalidTransition as exc:
        state.audit.record(ACCOUNT_UPDATED, FAILURE, action_of(request), user_id=user.user_id,
                           username=user.username, account_id=account_id if known else None,
                           source=client_address(request),
                           details={"reason": "invalid_transition",
                                    "previous_status": state.accounts.status_of(account_id),
                                    "new_status": body.new_status})
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    state.audit.record(ACCOUNT_UPDATED, SUCCESS, action_of(request), user_id=user.user_id,
                       username=user.username, account_id=account_id,
                       source=client_address(request),
                       details={"previous_status": entry.previous_status,
                                "new_status": entry.updated_status,
                                "has_notes": bool(entry.resolution_notes)})
    return {"account_id": account_id, "account_status": entry.updated_status,
            "review_entry": entry.to_dict()}
