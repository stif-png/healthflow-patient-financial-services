import pytest

from validation import patient_validation as pv


def rules(issues):
    return [i.rule_id for i in issues]


def test_clean_record_passes_every_patient_check(clean_record):
    assert pv.check_missing_registration(clean_record) == []
    assert pv.check_missing_billing(clean_record) == []
    assert pv.check_date_formats(clean_record) == []
    assert pv.check_conflicting_dates(clean_record) == []
    assert pv.check_claim_dates(clean_record) == []
    assert pv.check_financial_values(clean_record) == []


@pytest.mark.parametrize("field, rule_id", [
    ("first_name", "MISSING_FIRST_NAME"),
    ("last_name", "MISSING_LAST_NAME"),
    ("date_of_birth", "MISSING_DATE_OF_BIRTH"),
    ("service_date", "MISSING_SERVICE_DATE"),
])
def test_missing_registration_field(clean_record, field, rule_id):
    clean_record[field] = ""
    assert rules(pv.check_missing_registration(clean_record)) == [rule_id]


def test_whitespace_only_counts_as_missing(clean_record):
    clean_record["first_name"] = "   "
    assert rules(pv.check_missing_registration(clean_record)) == ["MISSING_FIRST_NAME"]


@pytest.mark.parametrize("field, rule_id", [
    ("total_charge", "MISSING_TOTAL_CHARGE"),
    ("billing_address", "MISSING_BILLING_ADDRESS"),
])
def test_missing_billing_field(clean_record, field, rule_id):
    clean_record[field] = ""
    assert rules(pv.check_missing_billing(clean_record)) == [rule_id]


@pytest.mark.parametrize("bad_value", ["03/10/2026", "2026-13-01", "2026-02-30", "yesterday"])
def test_invalid_date_format(clean_record, bad_value):
    clean_record["service_date"] = bad_value
    issues = pv.check_date_formats(clean_record)
    assert rules(issues) == ["INVALID_DATE_FORMAT"]
    assert issues[0].field == "service_date"


def test_dob_after_service_date(clean_record):
    clean_record["date_of_birth"] = "2026-05-01"
    issues = pv.check_conflicting_dates(clean_record)
    assert rules(issues) == ["DOB_AFTER_SERVICE_DATE"]
    assert issues[0].severity == "High"


def test_claim_submitted_before_service_date(clean_record):
    clean_record["submission_date"] = "2026-03-01"
    issues = pv.check_claim_dates(clean_record)
    assert rules(issues) == ["CLAIM_BEFORE_SERVICE_DATE"]
    assert issues[0].severity == "High"


def test_claim_on_service_date_or_unsubmitted_is_fine(clean_record):
    clean_record["submission_date"] = clean_record["service_date"]
    assert pv.check_claim_dates(clean_record) == []
    clean_record["submission_date"] = ""      # claim not submitted yet
    assert pv.check_claim_dates(clean_record) == []


def test_negative_charge(clean_record):
    clean_record["total_charge"] = "-50.00"
    assert rules(pv.check_financial_values(clean_record)) == ["NEGATIVE_AMOUNT"]


def test_non_numeric_amount(clean_record):
    clean_record["outstanding_balance"] = "twelve dollars"
    assert rules(pv.check_financial_values(clean_record)) == ["INVALID_AMOUNT"]


def test_balance_greater_than_charge(clean_record):
    clean_record["outstanding_balance"] = "1250.01"
    assert rules(pv.check_financial_values(clean_record)) == ["BALANCE_EXCEEDS_CHARGE"]


def test_balance_equal_to_charge_is_fine(clean_record):
    clean_record["outstanding_balance"] = "1250.00"
    assert pv.check_financial_values(clean_record) == []


def test_issue_explains_why(clean_record):
    clean_record["date_of_birth"] = ""
    issue = pv.check_missing_registration(clean_record)[0]
    assert issue.account_id == "HF-9001"
    assert issue.explanation and issue.recommended_action
    assert issue.status == "Requires review"


def test_blank_billing_code_is_flagged_when_column_exists(clean_record):
    clean_record["billing_code"] = ""
    assert rules(pv.check_missing_billing(clean_record)) == ["MISSING_BILLING_CODE"]
