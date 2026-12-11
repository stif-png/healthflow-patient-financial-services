"""Shared building blocks: the Issue result type, severities and helpers.

Why a dataclass? Every check returns results in the SAME shape, so the
report, the tests and (later) the database can all rely on the same fields.
"""
from dataclasses import dataclass, asdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# Severity levels from the project brief, most serious first.
CRITICAL = "Critical"
HIGH = "High"
MEDIUM = "Medium"
LOW = "Low"
SEVERITY_ORDER = {CRITICAL: 0, HIGH: 1, MEDIUM: 2, LOW: 3}

# The one date format HealthFlow accepts in its data files (ISO 8601).
DATE_FORMAT = "%Y-%m-%d"


@dataclass(frozen=True)
class Issue:
    """One problem found on one account."""

    account_id: str
    rule_id: str              # stable machine name, e.g. "MISSING_POLICY_NUMBER"
    category: str             # e.g. "Missing information", "Insurance"
    severity: str             # Critical / High / Medium / Low
    field: str                # which column the problem is about
    explanation: str          # WHY the record was flagged, in plain English
    recommended_action: str   # what a PFS employee should do next
    status: str = "Requires review"

    def to_dict(self) -> dict:
        return asdict(self)


def is_blank(value) -> bool:
    """True for None, empty strings and strings that are only spaces."""
    return value is None or str(value).strip() == ""


def parse_date(value):
    """Return a date if `value` is a valid YYYY-MM-DD string, else None.

    Blank values also return None. Callers decide whether "None" means
    "missing" or "badly formatted" by checking is_blank() first.
    """
    if is_blank(value):
        return None
    try:
        return datetime.strptime(str(value).strip(), DATE_FORMAT).date()
    except ValueError:
        return None


def parse_amount(value):
    """Return a Decimal for a money string like '1250.00', else None.

    Decimal (not float) is used for money so 0.1 + 0.2 is exactly 0.3.
    """
    if is_blank(value):
        return None
    try:
        return Decimal(str(value).strip())
    except InvalidOperation:
        return None
