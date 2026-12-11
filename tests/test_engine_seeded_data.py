"""End-to-end: does the engine find exactly the errors the generator planted?

data/generate_data.py is the single source of synthetic data. It writes an
answer key (planted_issues.csv) saying which account got which error, so we
can check the engine against it: every planted error found, nothing else flagged.
"""
import csv

import pytest

from data.generate_data import build_dataset, write_csv
from validation.engine import load_from_tables, validate_accounts

# Which validation rule(s) should fire for each kind of planted error.
# A planted error that blanks one of several fields can fire any one of them.
EXPECTED_RULES = {
    "missing_insurance": {"MISSING_INSURANCE_PROVIDER", "MISSING_POLICY_NUMBER",
                          "MISSING_SUBSCRIBER_ID"},
    "expired_coverage": {"COVERAGE_EXPIRED"},
    "incomplete_billing": {"MISSING_TOTAL_CHARGE", "MISSING_BILLING_CODE"},
    "invalid_policy_format": {"INVALID_POLICY_FORMAT"},
    "conflicting_dates": {"CLAIM_BEFORE_SERVICE_DATE"},
    "missing_date_of_birth": {"MISSING_DATE_OF_BIRTH"},
}
# Duplicates always get POSSIBLE_DUPLICATE_ACCOUNT. When the second
# registration kept the name (only case or spacing changed) they also get
# POSSIBLE_DUPLICATE_PATIENT; a typo in the name hides that one.
DUPLICATE_REQUIRED = {"POSSIBLE_DUPLICATE_ACCOUNT"}
DUPLICATE_ALLOWED = DUPLICATE_REQUIRED | {"POSSIBLE_DUPLICATE_PATIENT"}
# Planted on purpose but checked by Module B (tests/test_claims.py), not Module A.
MODULE_B_ISSUES = {"missing_authorization"}


def check_against_answer_key(issues, planted_rows):
    found: dict[str, set[str]] = {}
    for issue in issues:
        found.setdefault(issue.account_id, set()).add(issue.rule_id)

    expected_flagged = set()
    for row in planted_rows:
        account, kind = row["account_id"], row["issue_type"]
        rules = found.get(account, set())
        if kind in MODULE_B_ISSUES:
            assert rules == set(), f"{account} ({kind}) is Module B's job, got {rules}"
        elif kind == "duplicate_account":
            original = row["related_account_id"]
            for acc in (account, original):
                got = found.get(acc, set())
                assert DUPLICATE_REQUIRED <= got <= DUPLICATE_ALLOWED, f"{acc}: {got}"
                expected_flagged.add(acc)
        else:
            assert len(rules) == 1 and rules <= EXPECTED_RULES[kind], \
                f"{account} ({kind}) expected one of {EXPECTED_RULES[kind]}, got {rules}"
            expected_flagged.add(account)

    unexpected = set(found) - expected_flagged
    assert unexpected == set(), f"clean accounts were flagged: {sorted(unexpected)[:5]}"


# (1000, 55) is a dataset where two fictional people would share a name and
# birthday by chance; it guards the generator's avoid_accidental_twins().
@pytest.mark.parametrize("count, seed", [(500, 42), (500, 7), (500, 2026), (1000, 55)])
def test_engine_finds_every_planted_issue_and_nothing_else(tmp_path, count, seed):
    data = build_dataset(count, seed)
    for name in ("patients", "accounts", "insurance", "claims"):
        write_csv(tmp_path / f"{name}.csv", getattr(data, name))

    issues = validate_accounts(load_from_tables(tmp_path))
    check_against_answer_key(issues, data.planted)


def test_committed_sample_data_matches_answer_key():
    issues = validate_accounts(load_from_tables("data/sample_data"))
    with open("data/sample_data/planted_issues.csv", newline="") as f:
        check_against_answer_key(issues, list(csv.DictReader(f)))


def test_load_from_tables_joins_patient_insurance_and_claims(tmp_path):
    (tmp_path / "patients.csv").write_text(
        "patient_id,first_name,last_name,date_of_birth,address\n"
        "P-1,Avery,Lockwood,1980-02-14,12 Maple Ave\n")
    (tmp_path / "insurance.csv").write_text(
        "insurance_id,patient_id,provider_name,policy_number,subscriber_id,coverage_start,coverage_end\n"
        "INS-1,P-1,Bluepoint,BLU123456789,SUB-1,2025-01-01,2025-12-31\n")
    (tmp_path / "accounts.csv").write_text(
        "account_id,patient_id,service_date,total_charge,outstanding_balance\n"
        "HF-1,P-1,2026-03-10,100.00,0.00\n"
        "HF-2,P-404,2026-03-10,100.00,0.00\n")   # patient + insurance missing
    (tmp_path / "claims.csv").write_text(
        "claim_id,account_id,submission_date\n"
        "CLM-1,HF-1,2026-03-01\n")
    df = load_from_tables(tmp_path)
    found = {(i.account_id, i.rule_id) for i in validate_accounts(df)}
    assert ("HF-1", "COVERAGE_EXPIRED") in found
    assert ("HF-1", "CLAIM_BEFORE_SERVICE_DATE") in found
    assert ("HF-2", "MISSING_INSURANCE_PROVIDER") in found
    assert ("HF-2", "MISSING_FIRST_NAME") in found
