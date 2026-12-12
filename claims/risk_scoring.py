"""Module B: turn an account's issues into a risk level and a priority score.

Both are plain, documented rules (see docs/claim_risk_rules.md), not a
machine-learning model. Anyone can read this file and work out by hand why an
account got its level and score, which is the point: a reviewer should be able
to explain every flag to a supervisor.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from validation.models import CRITICAL, HIGH, LOW, MEDIUM, SEVERITY_ORDER, Issue, \
    parse_amount, parse_date

# ---------------------------------------------------------------------------
# Timely filing. Real payers set their own deadlines (often 90 days to a year
# after the service). HealthFlow uses ONE SIMULATED window for every payer.
# ---------------------------------------------------------------------------
FILING_WINDOW_DAYS = 90
DUE_SOON_DAYS = 14          # "deadline is close" warning threshold


def filing_deadline(record: dict):
    """Service date + the filing window, or None if the service date is unusable."""
    service = parse_date(record.get("service_date"))
    return service + timedelta(days=FILING_WINDOW_DAYS) if service else None


def days_to_deadline(record: dict, as_of: date):
    """Days left to file (negative = deadline passed). None if it doesn't apply.

    Only claims that have not been sent yet race a filing deadline. Once a
    claim is submitted, the clock that matters is the payer's, not ours.
    """
    if record.get("claim_status") not in ("not_submitted", ""):
        return None
    deadline = filing_deadline(record)
    return (deadline - as_of).days if deadline else None


# ---------------------------------------------------------------------------
# Risk level: the account takes the level of its worst issue.
# ---------------------------------------------------------------------------
def classify(issues: list[Issue]):
    """Worst severity among the issues (Critical > High > Medium > Low), or None."""
    if not issues:
        return None
    return min((i.severity for i in issues), key=SEVERITY_ORDER.get)


# ---------------------------------------------------------------------------
# Priority score (0-100). Four parts, each with a cap, so no single factor can
# drown out the others. The breakdown is kept so the report can show it.
# ---------------------------------------------------------------------------
SEVERITY_POINTS = {CRITICAL: 40, HIGH: 30, MEDIUM: 15, LOW: 5}   # worst issue only
EXTRA_ISSUE_POINTS, EXTRA_ISSUE_CAP = 5, 15                      # each further issue
# (days left <= threshold, points). Checked in order; first match wins.
DEADLINE_POINTS = [(-1, 25), (DUE_SOON_DAYS, 20), (30, 10)]
# (claim amount >= threshold, points). Checked in order; first match wins.
EXPOSURE_POINTS = [(Decimal(5000), 20), (Decimal(1000), 12), (Decimal(250), 6)]


@dataclass
class PriorityScore:
    total: int
    breakdown: dict = field(default_factory=dict)   # factor name -> points

    def explain(self) -> str:
        return " + ".join(f"{name} {pts}" for name, pts in self.breakdown.items()) \
            + f" = {self.total}"


def exposure_amount(record: dict):
    """Money at stake: the claim amount, falling back to the account's charge."""
    for key in ("claim_amount", "total_charge"):
        amount = parse_amount(record.get(key))
        if amount is not None:
            return amount
    return None


def priority_score(issues: list[Issue], record: dict, as_of: date) -> PriorityScore:
    if not issues:
        return PriorityScore(0, {})

    severity = SEVERITY_POINTS[classify(issues)]
    extra = min((len(issues) - 1) * EXTRA_ISSUE_POINTS, EXTRA_ISSUE_CAP)

    deadline = 0
    days = days_to_deadline(record, as_of)
    if days is not None:
        for limit, points in DEADLINE_POINTS:
            if days <= limit:
                deadline = points
                break

    exposure = 0
    amount = exposure_amount(record)
    if amount is not None:
        for threshold, points in EXPOSURE_POINTS:
            if amount >= threshold:
                exposure = points
                break

    breakdown = {"severity": severity, "extra issues": extra,
                 "deadline": deadline, "exposure": exposure}
    return PriorityScore(sum(breakdown.values()), breakdown)

