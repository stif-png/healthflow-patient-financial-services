"""Checks on patient registration, billing and date/financial consistency."""
from .models import (HIGH, MEDIUM, Issue, is_blank, parse_amount, parse_date)

# Registration fields every account must have.
# field name -> (rule_id, severity, human label)
REQUIRED_REGISTRATION_FIELDS = {
    "first_name": ("MISSING_FIRST_NAME", MEDIUM, "patient first name"),
    "last_name": ("MISSING_LAST_NAME", MEDIUM, "patient last name"),
    "date_of_birth": ("MISSING_DATE_OF_BIRTH", MEDIUM, "patient date of birth"),
    "service_date": ("MISSING_SERVICE_DATE", HIGH, "service date"),
}

# Billing fields needed before a claim can be built.
REQUIRED_BILLING_FIELDS = {
    "total_charge": ("MISSING_TOTAL_CHARGE", HIGH, "total charge"),
    "billing_address": ("MISSING_BILLING_ADDRESS", MEDIUM, "billing address"),
    "billing_code": ("MISSING_BILLING_CODE", HIGH, "billing code"),
}

DATE_FIELDS = ["date_of_birth", "service_date", "coverage_start", "coverage_end",
               "submission_date"]


def check_missing_registration(record: dict) -> list[Issue]:
    issues = []
    for field, (rule_id, severity, label) in REQUIRED_REGISTRATION_FIELDS.items():
        if is_blank(record.get(field)):
            issues.append(Issue(
                account_id=record["account_id"],
                rule_id=rule_id,
                category="Missing information",
                severity=severity,
                field=field,
                explanation=f"The {label} is blank. Registration is incomplete, "
                            "so the account cannot be verified or billed reliably.",
                recommended_action=f"Confirm the {label} with the patient or the "
                                   "registration record and update the account.",
            ))
    return issues


def check_missing_billing(record: dict) -> list[Issue]:
    issues = []
    for field, (rule_id, severity, label) in REQUIRED_BILLING_FIELDS.items():
        if field not in record:
            continue  # this dataset doesn't have the column at all (e.g. billing_code)
        if is_blank(record[field]):
            issues.append(Issue(
                account_id=record["account_id"],
                rule_id=rule_id,
                category="Missing information",
                severity=severity,
                field=field,
                explanation=f"The {label} is blank. A claim or patient statement "
                            "cannot be produced without it.",
                recommended_action=f"Review the charge entry and billing details and "
                                   f"add the missing {label}.",
            ))
    return issues


def check_date_formats(record: dict) -> list[Issue]:
    """Flag dates that are present but not in YYYY-MM-DD form (e.g. 03/14/2026)."""
    issues = []
    for field in DATE_FIELDS:
        value = record.get(field)
        if not is_blank(value) and parse_date(value) is None:
            issues.append(Issue(
                account_id=record["account_id"],
                rule_id="INVALID_DATE_FORMAT",
                category="Data consistency",
                severity=MEDIUM,
                field=field,
                explanation=f"'{value}' is not a valid date in YYYY-MM-DD format, "
                            "so date-based checks cannot run on this field.",
                recommended_action=f"Correct {field} to a real date in YYYY-MM-DD format.",
            ))
    return issues


def check_conflicting_dates(record: dict) -> list[Issue]:
    """A patient cannot receive a service before they were born."""
    dob = parse_date(record.get("date_of_birth"))
    service = parse_date(record.get("service_date"))
    if dob and service and dob > service:
        return [Issue(
            account_id=record["account_id"],
            rule_id="DOB_AFTER_SERVICE_DATE",
            category="Data consistency",
            severity=HIGH,
            field="date_of_birth",
            explanation=f"Date of birth ({dob}) is after the service date ({service}). "
                        "One of the two dates was almost certainly entered incorrectly.",
            recommended_action="Verify the date of birth and service date against "
                               "registration and encounter records.",
        )]
    return []


def check_claim_dates(record: dict) -> list[Issue]:
    """A claim cannot be submitted to the insurer before the visit happened."""
    service = parse_date(record.get("service_date"))
    submitted = parse_date(record.get("submission_date"))
    if service and submitted and submitted < service:
        return [Issue(
            account_id=record["account_id"],
            rule_id="CLAIM_BEFORE_SERVICE_DATE",
            category="Data consistency",
            severity=HIGH,
            field="submission_date",
            explanation=f"The claim was submitted on {submitted}, before the service "
                        f"date ({service}). One of the dates is wrong, and the payer "
                        "may reject the claim.",
            recommended_action="Compare the claim submission date with the encounter "
                               "record and correct whichever date is wrong.",
        )]
    return []


def check_financial_values(record: dict) -> list[Issue]:
    """Charges and balances must be numbers, not negative, and balance <= charge."""
    issues = []
    account_id = record["account_id"]
    parsed = {}
    for field in ("total_charge", "outstanding_balance"):
        value = record.get(field)
        if is_blank(value):
            continue  # blank charge is handled by check_missing_billing
        amount = parse_amount(value)
        if amount is None:
            issues.append(Issue(
                account_id, "INVALID_AMOUNT", "Financial", MEDIUM, field,
                f"'{value}' is not a valid dollar amount.",
                f"Correct {field} to a numeric amount such as 1250.00.",
            ))
        elif amount < 0:
            issues.append(Issue(
                account_id, "NEGATIVE_AMOUNT", "Financial", HIGH, field,
                f"{field} is negative ({amount}). Charges and balances in this "
                "simulation should never be below zero.",
                "Review the charge and payment postings for a reversal or entry error.",
            ))
        else:
            parsed[field] = amount

    charge = parsed.get("total_charge")
    balance = parsed.get("outstanding_balance")
    if charge is not None and balance is not None and balance > charge:
        issues.append(Issue(
            account_id, "BALANCE_EXCEEDS_CHARGE", "Financial", MEDIUM,
            "outstanding_balance",
            f"Outstanding balance ({balance}) is larger than the total charge "
            f"({charge}). The patient may be billed more than was charged.",
            "Reconcile charges, payments and adjustments before sending a statement.",
        ))
    return issues
