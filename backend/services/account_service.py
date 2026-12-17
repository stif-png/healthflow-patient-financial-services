"""Patient accounts for the API: listing, detail, status updates and export.

Reads the same synthetic CSVs as the rest of HealthFlow and reuses Module A
and Module B (through dashboard.metrics) for issues and risk levels. Status
changes and review history are kept in memory: they last until the API
restarts and never change the CSV files. Saving them to PostgreSQL
(patient_accounts and account_review_history) is planned.

DATA MINIMIZATION: each response carries only what that screen needs.
The list and the export show identifiers, status and risk, no patient names.
The detail view shows the patient's name and birth date (needed to confirm
you have the right person) but masks the policy number to its last four
characters and leaves out phone and address.
"""
import threading
from dataclasses import dataclass
from functools import lru_cache
from datetime import date, datetime

import pandas as pd

from dashboard.metrics import (DEFAULT_DATA, GENERATOR_TODAY, NO_RISK, RESOLVED_STATUSES,
                               REVIEWED_STATUSES, DashboardData, build_dashboard_data)
from validation.engine import load_from_tables

ACCOUNT_STATUSES = ("open", "pending_review", "under_review", "resolved", "closed")

# The review workflow from the brief: open -> under review -> resolved / dismissed (closed).
ALLOWED_TRANSITIONS = {
    "open": {"pending_review", "under_review"},
    "pending_review": {"open", "under_review"},
    "under_review": {"pending_review", "resolved", "closed"},
    "resolved": {"under_review", "closed"},      # reopen, or close for good
    "closed": {"under_review"},                  # reopen
}
STATUSES_NEEDING_NOTES = {"resolved", "closed"}  # "resolve or dismiss with a documented reason"


class AccountNotFound(Exception):
    pass


class InvalidTransition(ValueError):
    pass


@dataclass(frozen=True)
class ReviewEntry:
    account_id: str
    reviewer_id: int
    reviewer: str
    previous_status: str
    updated_status: str
    resolution_notes: str
    timestamp: datetime

    def to_dict(self) -> dict:
        return {**self.__dict__, "timestamp": self.timestamp.isoformat(timespec="seconds")}


def mask(value: str, keep: int = 4) -> str:
    """'BPH501652580' -> '********2580'. Blank stays blank."""
    value = str(value or "")
    if not value:
        return ""
    return "*" * max(0, len(value) - keep) + value[-keep:]


def _text(value) -> str:
    return "" if value is None or (isinstance(value, float) and pd.isna(value)) else str(value)


@lru_cache(maxsize=4)
def _load(folder: str, as_of: date):
    """Read the CSVs and run Modules A and B once per folder (cached: tests build many apps).

    The cached tables are never modified; status changes live in AccountService.
    """
    raw = load_from_tables(folder)
    records = {r["account_id"]: r for r in raw.to_dict(orient="records")}
    return records, build_dashboard_data(raw, as_of)


class AccountService:
    def __init__(self, folder=DEFAULT_DATA, as_of: date = GENERATOR_TODAY):
        self._lock = threading.Lock()
        self._records, self._data = _load(str(folder), as_of)
        self._status: dict[str, str] = {}            # account_id -> status changed through the API
        self._history: list[ReviewEntry] = []

    # --- current state ---
    def exists(self, account_id: str) -> bool:
        return account_id in self._records

    def status_of(self, account_id: str) -> str:
        return self._status.get(account_id, self._records[account_id]["account_status"])

    def current_data(self) -> DashboardData:
        """The dashboard tables with API status changes applied (for KPIs and lists)."""
        acc = self._data.accounts.copy()
        if self._status:
            acc["account_status"] = acc["account_id"].map(lambda a: self._status.get(a)).fillna(
                acc["account_status"])
            acc["is_resolved"] = acc["account_status"].isin(RESOLVED_STATUSES)
            acc["is_reviewed"] = acc["account_status"].isin(REVIEWED_STATUSES)
            acc["needs_review"] = acc["is_flagged"] & ~acc["is_resolved"]
        return DashboardData(acc, self._data.issues, self._data.as_of)

    # --- list / export ---
    def summaries(self, risk_level: str | None = None, status: str | None = None,
                  needs_review: bool | None = None, limit: int = 50, offset: int = 0) -> list[dict]:
        """Accounts sorted by priority score, highest first. No patient names."""
        acc = self.current_data().accounts
        if risk_level:
            acc = acc[acc["risk_level"] == risk_level]
        if status:
            acc = acc[acc["account_status"] == status]
        if needs_review is not None:
            acc = acc[acc["needs_review"] == needs_review]
        acc = acc.sort_values(["priority_score", "account_id"], ascending=[False, True])
        acc = acc.iloc[offset: offset + limit]
        return [{
            "account_id": r.account_id,
            "account_status": r.account_status,
            "service_date": r.service_date.date().isoformat() if pd.notna(r.service_date) else None,
            "risk_level": r.risk_level,
            "priority_score": int(r.priority_score),
            "issue_count": int(r.issue_count),
            "needs_review": bool(r.needs_review),
        } for r in acc.itertuples()]

    # --- detail ---
    def detail(self, account_id: str) -> dict:
        if account_id not in self._records:
            raise AccountNotFound(account_id)
        rec = self._records[account_id]
        row = self._data.accounts.loc[self._data.accounts["account_id"] == account_id].iloc[0]
        issues = self._data.issues[self._data.issues["account_id"] == account_id]
        return {
            "account_id": account_id,
            "account_status": self.status_of(account_id),
            "patient": {
                "patient_id": _text(rec.get("patient_id")),
                "first_name": _text(rec.get("first_name")),
                "last_name": _text(rec.get("last_name")),
                "date_of_birth": _text(rec.get("date_of_birth")),
            },
            "insurance": {
                "provider": _text(rec.get("insurance_provider")),
                "policy_number_masked": mask(rec.get("policy_number")),
                "coverage_start": _text(rec.get("coverage_start")),
                "coverage_end": _text(rec.get("coverage_end")),
            },
            "service_date": _text(rec.get("service_date")),
            "service_description": _text(rec.get("service_description")),
            "claim": {
                "claim_id": _text(rec.get("claim_id")),
                "claim_status": _text(rec.get("claim_status")),
                "authorization_status": _text(rec.get("authorization_status")),
            },
            "risk_level": row["risk_level"],
            "priority_score": int(row["priority_score"]),
            "score_breakdown": row["score_breakdown"] if row["risk_level"] != NO_RISK else "",
            "issues": [{
                "rule_id": i.rule_id,
                "category": i.category,
                "severity": i.severity,
                "explanation": i.explanation,
                "potential_consequence": i.consequence,
                "recommended_action": i.recommended_action,
                "source": i.source,
            } for i in issues.itertuples()],
            "review_history": [h.to_dict() for h in self.history(account_id)],
        }

    def history(self, account_id: str) -> list[ReviewEntry]:
        return [h for h in self._history if h.account_id == account_id]

    # --- update ---
    def update_status(self, account_id: str, new_status: str, notes: str | None,
                      reviewer_id: int, reviewer: str, now: datetime) -> ReviewEntry:
        if account_id not in self._records:
            raise AccountNotFound(account_id)
        if new_status not in ACCOUNT_STATUSES:
            raise InvalidTransition(f"Unknown status {new_status!r}.")
        notes = (notes or "").strip()
        with self._lock:
            previous = self.status_of(account_id)
            if new_status not in ALLOWED_TRANSITIONS[previous]:
                allowed = ", ".join(sorted(ALLOWED_TRANSITIONS[previous]))
                raise InvalidTransition(
                    f"Cannot move an account from {previous!r} to {new_status!r}. Allowed: {allowed}.")
            if new_status in STATUSES_NEEDING_NOTES and not notes:
                raise InvalidTransition(f"A reason (notes) is required to mark an account {new_status!r}.")
            entry = ReviewEntry(account_id, reviewer_id, reviewer, previous, new_status, notes,
                                now.replace(microsecond=0))
            self._status[account_id] = new_status
            self._history.append(entry)
            return entry
