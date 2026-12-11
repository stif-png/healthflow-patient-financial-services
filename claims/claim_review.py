"""Module B: simulated pre-submission claim review.

How it works, in three steps:

1. Run Module A's record validation (validation/engine.py). Missing billing
   fields, expired coverage, bad insurance data, coverage-date conflicts and
   duplicate candidates are already found there, so Module B reuses them
   instead of checking the same thing twice.
2. Add the checks that only make sense for a claim (below): prior
   authorization, the timely-filing deadline and earlier denials.
3. For each account, attach a potential consequence to every issue, then
   classify the account and give it a priority score (claims/risk_scoring.py).

Paid claims are skipped: the payer has already paid, so there is no denial
left to prevent. Their data problems still show up in Module A's report.

The output flags POTENTIAL problems. It does not decide coverage, guarantee
that a claim will be paid, or replace a billing professional's judgment.
"""
from dataclasses import dataclass
from datetime import date

import pandas as pd

from validation.engine import validate_accounts
from validation.models import HIGH, LOW, MEDIUM, SEVERITY_ORDER, Issue, is_blank

from .risk_scoring import (CRITICAL, DUE_SOON_DAYS, FILING_WINDOW_DAYS, PriorityScore,
                           classify, days_to_deadline, filing_deadline, priority_score)

SKIPPED_CLAIM_STATUSES = {"paid"}


# ---------------------------------------------------------------------------
# Claim-only checks. Same shape as Module A's checks: record in, Issues out.
# ---------------------------------------------------------------------------
def _is_true(value) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes", "y", "t")


def check_authorization(record: dict) -> list[Issue]:
    """Services that need prior authorization must have it approved."""
    if not _is_true(record.get("requires_authorization", "")):
        return []
    status = str(record.get("authorization_status", "")).strip().lower()
    service = record.get("service_description") or record.get("billing_code") or "This service"
    if status == "approved":
        return []
    if status == "pending":
        return [Issue(
            account_id=record["account_id"],
            rule_id="AUTHORIZATION_PENDING",
            category="Authorization",
            severity=MEDIUM,
            field="authorization_status",
            explanation=f"{service} requires prior authorization and the request is "
                        "still pending with the payer.",
            recommended_action="Follow up on the authorization request and hold the "
                               "claim until it is approved.",
            status="Pending review",
        )]
    # "missing", blank, or "not_required" on a service that does need it.
    return [Issue(
        account_id=record["account_id"],
        rule_id="MISSING_AUTHORIZATION",
        category="Authorization",
        severity=HIGH,
        field="authorization_status",
        explanation=f"{service} requires prior authorization, but none is on file "
                    f"(status: '{status or 'blank'}').",
        recommended_action="Verify authorization requirements and confirm documentation "
                           "before claim submission.",
        status="Pending review",
    )]


def check_filing_deadline(record: dict, as_of: date) -> list[Issue]:
    """Unsent claims must go out within the (simulated) timely-filing window."""
    days = days_to_deadline(record, as_of)
    if days is None:
        return []
    deadline = filing_deadline(record)
    if days < 0:
        return [Issue(
            account_id=record["account_id"],
            rule_id="FILING_DEADLINE_PASSED",
            category="Timely filing",
            severity=CRITICAL,
            field="service_date",
            explanation=f"The claim has not been submitted and the simulated "
                        f"{FILING_WINDOW_DAYS}-day filing window ended on {deadline} "
                        f"({-days} days ago).",
            recommended_action="Escalate to a supervisor today: check the payer's actual "
                               "filing limit and any late-filing exception.",
            status="Pending review",
        )]
    if days <= DUE_SOON_DAYS:
        return [Issue(
            account_id=record["account_id"],
            rule_id="FILING_DEADLINE_SOON",
            category="Timely filing",
            severity=MEDIUM,
            field="service_date",
            explanation=f"The claim has not been submitted and the simulated filing "
                        f"deadline is {deadline} ({days} days left).",
            recommended_action="Resolve any open issues and submit the claim before "
                               "the deadline.",
            status="Pending review",
        )]
    return []


def check_prior_denial(record: dict) -> list[Issue]:
    """A denied claim is a warning: the same mistake can be resubmitted."""
    if record.get("claim_status") != "denied":
        return []
    reason = record.get("denial_reason")
    reason_text = f"'{reason}'" if not is_blank(reason) else "no reason recorded"
    return [Issue(
        account_id=record["account_id"],
        rule_id="PRIOR_DENIAL",
        category="Claim history",
        severity=LOW,
        field="denial_reason",
        explanation=f"The payer already denied this claim ({reason_text}).",
        recommended_action="Confirm the denial reason has been fixed before "
                           "resubmitting or appealing.",
        status="Pending review",
    )]


# ---------------------------------------------------------------------------
# Potential consequence of each kind of issue, shown next to the issue.
# ---------------------------------------------------------------------------
CONSEQUENCE_BY_RULE = {
    "MISSING_AUTHORIZATION": "Insurance claim denial or delayed reimbursement.",
    "AUTHORIZATION_PENDING": "Denial if the claim is sent before authorization is approved.",
    "FILING_DEADLINE_PASSED": "Payer may refuse the claim as late; the balance may become "
                              "uncollectable.",
    "FILING_DEADLINE_SOON": "Claim may be refused as late if it misses the deadline.",
    "PRIOR_DENIAL": "Repeat denial if the original problem is not corrected.",
    "COVERAGE_EXPIRED": "Denial for no active coverage on the date of service.",
    "SERVICE_BEFORE_COVERAGE": "Denial for no active coverage on the date of service.",
}
CONSEQUENCE_BY_CATEGORY = {
    "Insurance": "Rejection or denial because the claim cannot be matched to valid coverage.",
    "Missing information": "Claim rejected as incomplete and sent back for correction.",
    "Data consistency": "Claim rejected or delayed while dates are corrected.",
    "Financial": "Incorrect billed amount, leading to under- or over-payment.",
    "Duplicate record": "Denial as a duplicate claim, or the patient billed twice.",
}


def potential_consequence(issue: Issue) -> str:
    return (CONSEQUENCE_BY_RULE.get(issue.rule_id)
            or CONSEQUENCE_BY_CATEGORY.get(issue.category)
            or "Possible processing delay.")


# ---------------------------------------------------------------------------
# Putting it together.
# ---------------------------------------------------------------------------
@dataclass
class AccountRisk:
    """Everything a reviewer needs about one flagged account."""

    account_id: str
    claim_id: str
    claim_status: str
    risk_level: str
    score: PriorityScore
    issues: list[Issue]

    def to_rows(self) -> list[dict]:
        """One flat row per issue, for CSV export (and later the database)."""
        return [{
            "account_id": self.account_id,
            "claim_id": self.claim_id,
            "claim_status": self.claim_status,
            "account_risk_level": self.risk_level,
            "priority_score": self.score.total,
            "rule_id": i.rule_id,
            "issue_risk_level": i.severity,
            "explanation": i.explanation,
            "potential_consequence": potential_consequence(i),
            "recommended_action": i.recommended_action,
            "status": "Pending review",
        } for i in self.issues]


def claim_checks(record: dict, as_of: date) -> list[Issue]:
    return (check_authorization(record)
            + check_filing_deadline(record, as_of)
            + check_prior_denial(record))


def review_claims(df: pd.DataFrame, as_of: date | None = None) -> list[AccountRisk]:
    """Review every account whose claim isn't paid. Highest priority first."""
    as_of = as_of or date.today()
    module_a: dict[str, list[Issue]] = {}
    for issue in validate_accounts(df):
        module_a.setdefault(issue.account_id, []).append(issue)

    results = []
    for record in df.to_dict(orient="records"):
        if record.get("claim_status") in SKIPPED_CLAIM_STATUSES:
            continue
        issues = module_a.get(record["account_id"], []) + claim_checks(record, as_of)
        if not issues:
            continue
        issues.sort(key=lambda i: (SEVERITY_ORDER[i.severity], i.rule_id))
        results.append(AccountRisk(
            account_id=record["account_id"],
            claim_id=record.get("claim_id", ""),
            claim_status=record.get("claim_status", ""),
            risk_level=classify(issues),
            score=priority_score(issues, record, as_of),
            issues=issues,
        ))
    results.sort(key=lambda r: (-r.score.total, r.account_id))
    return results
