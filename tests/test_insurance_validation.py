import pytest

from validation import insurance_validation as iv


def rules(issues):
    return [i.rule_id for i in issues]


def test_clean_record_passes_every_insurance_check(clean_record):
    assert iv.check_missing_insurance(clean_record) == []
    assert iv.check_policy_number_format(clean_record) == []
    assert iv.check_coverage_period(clean_record) == []


@pytest.mark.parametrize("field, rule_id, severity", [
    ("insurance_provider", "MISSING_INSURANCE_PROVIDER", "High"),
    ("policy_number", "MISSING_POLICY_NUMBER", "Medium"),
    ("subscriber_id", "MISSING_SUBSCRIBER_ID", "Medium"),
])
def test_missing_insurance_field(clean_record, field, rule_id, severity):
    clean_record[field] = ""
    issues = iv.check_missing_insurance(clean_record)
    assert rules(issues) == [rule_id]
    assert issues[0].severity == severity


@pytest.mark.parametrize("bad_policy", ["BLU-12345", "blu123456789", "BLU12345678",
                                        "1234567890AB", "BLU1234567890"])
def test_invalid_policy_format(clean_record, bad_policy):
    clean_record["policy_number"] = bad_policy
    assert rules(iv.check_policy_number_format(clean_record)) == ["INVALID_POLICY_FORMAT"]


def test_blank_policy_is_not_double_reported_as_bad_format(clean_record):
    clean_record["policy_number"] = ""
    assert iv.check_policy_number_format(clean_record) == []


def test_coverage_expired_before_service(clean_record):
    clean_record["coverage_end"] = "2026-03-09"   # one day before service
    assert rules(iv.check_coverage_period(clean_record)) == ["COVERAGE_EXPIRED"]


def test_service_on_last_day_of_coverage_is_covered(clean_record):
    clean_record["coverage_end"] = clean_record["service_date"]
    assert iv.check_coverage_period(clean_record) == []


def test_service_before_coverage_start(clean_record):
    clean_record["coverage_start"] = "2026-04-01"
    assert rules(iv.check_coverage_period(clean_record)) == ["SERVICE_BEFORE_COVERAGE"]


def test_reversed_coverage_dates(clean_record):
    clean_record["coverage_start"] = "2027-01-01"
    clean_record["coverage_end"] = "2026-01-01"
    assert rules(iv.check_coverage_period(clean_record)) == ["COVERAGE_DATES_REVERSED"]
