"""Supervisor features: dashboard numbers, CSV export, employee activity."""
import csv
import io

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from dashboard.metrics import kpis
from security.audit_logging import ACCOUNT_ACTIVITY_EVENTS, ACCOUNT_EXPORTED, SUCCESS
from security.authentication import User
from security.authorization import EXPORT_REPORTS, VIEW_DASHBOARD, VIEW_EMPLOYEE_ACTIVITY

from ..dependencies import AppState, action_of, client_address, get_state, require
from ..schemas.api import RiskLevel

router = APIRouter(tags=["reports"])


@router.get("/dashboard/summary")
def dashboard_summary(user: User = Depends(require(VIEW_DASHBOARD)),
                      state: AppState = Depends(get_state)):
    """The ten headline numbers from the operations dashboard, including API status changes."""
    return kpis(state.accounts.current_data())


@router.get("/reports/accounts.csv")
def export_accounts(request: Request,
                    risk_level: RiskLevel | None = None,
                    needs_review: bool | None = None,
                    limit: int = Query(50, ge=1, le=1000),
                    user: User = Depends(require(EXPORT_REPORTS)),
                    state: AppState = Depends(get_state)):
    """Download accounts as CSV, highest priority first. Identifiers, status and risk only, no names.

    Every export is logged with its size; large ones raise a LARGE_EXPORT alert.
    """
    rows = state.accounts.summaries(risk_level=risk_level, needs_review=needs_review, limit=limit)
    buffer = io.StringIO()
    columns = ["account_id", "account_status", "service_date", "risk_level",
               "priority_score", "issue_count", "needs_review"]
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    filters = ", ".join(f"{k}={v}" for k, v in (("risk_level", risk_level),
                        ("needs_review", needs_review)) if v is not None)
    state.audit.record(ACCOUNT_EXPORTED, SUCCESS, action_of(request), user_id=user.user_id,
                       username=user.username, source=client_address(request),
                       details={"record_count": len(rows), "filters": filters})
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="healthflow-accounts.csv"'})


@router.get("/activity")
def employee_activity(user_id: int | None = Query(None, ge=1),
                      limit: int = Query(100, ge=1, le=1000),
                      user: User = Depends(require(VIEW_EMPLOYEE_ACTIVITY)),
                      state: AppState = Depends(get_state)):
    """Who opened, changed or exported which accounts, newest first.

    Supervisors see account activity only. Logins, failed logins and admin
    changes are in the full audit log, which only administrators can read.
    """
    events = state.audit.events(user_id=user_id, event_types=ACCOUNT_ACTIVITY_EVENTS,
                                newest_first=True, limit=limit)
    return {"count": len(events), "events": [e.to_dict() for e in events]}
