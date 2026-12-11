"""Checks on insurance information and coverage dates."""
import re

from .models import HIGH, MEDIUM, Issue, is_blank, parse_date

# SIMULATED policy number format for this project (not a real payer rule):
# 3 capital letters followed by 9 digits, e.g. "BLU123456789".
POLICY_NUMBER_PATTERN = re.compile(r"^[A-Z]{3}\d{9}$")

REQUIRED_INSURANCE_FIELDS = {
    "insurance_provider": ("MISSING_INSURANCE_PROVIDER", HIGH, "insurance provider"),
    "policy_number": ("MISSING_POLICY_NUMBER", MEDIUM, "insurance policy number"),
    "subscriber_id": ("MISSING_SUBSCRIBER_ID", MEDIUM, "subscriber information"),
}


def check_missing_insurance(record: dict) -> list[Issue]:
    issues = []
    for field, (rule_id, severity, label) in REQUIRED_INSURANCE_FIELDS.items():
        if is_blank(record.get(field)):
            issues.append(Issue(
                account_id=record["account_id"],
                rule_id=rule_id,
                category="Insurance",
                severity=severity,
                field=field,
                explanation=f"The {label} is blank. Without it the claim cannot be "
                            "matched to the patient's coverage.",
                recommended_action="Review insurance information and verify the "
                                   "subscriber's policy details.",
            ))
    return issues


def check_policy_number_format(record: dict) -> list[Issue]:
    value = record.get("policy_number")
    if is_blank(value):
        return []  # blank is reported by check_missing_insurance instead
    if not POLICY_NUMBER_PATTERN.match(str(value).strip()):
        return [Issue(
            account_id=record["account_id"],
            rule_id="INVALID_POLICY_FORMAT",
            category="Insurance",
            severity=MEDIUM,
            field="policy_number",
            explanation=f"Policy number '{value}' does not match the expected format "
                        "(3 letters + 9 digits, e.g. BLU123456789). It may have been "
                        "mistyped.",
            recommended_action="Compare the policy number against the insurance card "
                               "or eligibility response and correct it.",
        )]
    return []


def check_coverage_period(record: dict) -> list[Issue]:
    """Service must fall inside coverage_start..coverage_end (inclusive)."""
    account_id = record["account_id"]
    start = parse_date(record.get("coverage_start"))
    end = parse_date(record.get("coverage_end"))
    service = parse_date(record.get("service_date"))

    if start and end and start > end:
        return [Issue(
            account_id, "COVERAGE_DATES_REVERSED", "Insurance", HIGH, "coverage_start",
            f"Coverage starts ({start}) after it ends ({end}). The coverage period "
            "is impossible, so eligibility cannot be confirmed.",
            "Re-verify eligibility with the payer and correct the coverage dates.",
        )]

    issues = []
    if service and end and service > end:
        issues.append(Issue(
            account_id, "COVERAGE_EXPIRED", "Insurance", HIGH, "coverage_end",
            f"Coverage ended on {end}, before the service date ({service}). The "
            "payer is likely to deny this claim for no active coverage.",
            "Run an eligibility check for the service date and ask the patient for "
            "updated insurance information.",
        ))
    if service and start and service < start:
        issues.append(Issue(
            account_id, "SERVICE_BEFORE_COVERAGE", "Insurance", HIGH, "coverage_start",
            f"Service date ({service}) is before coverage started ({start}).",
            "Confirm whether other coverage applied on the service date.",
        ))
    return issues
