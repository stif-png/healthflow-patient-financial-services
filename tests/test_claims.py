"""Tests for Module B: claim review checks, risk levels and the priority score."""
from datetime import date, timedelta

import pandas as pd
import pytest

from claims.claim_review import (AccountRisk, check_authorization, check_filing_deadline,
                                 check_prior_denial, potential_consequence, review_claims)
from claims.report import build_report
from claims.risk_scoring import (FILING_WINDOW_DAYS, classify, days_to_deadline,
                                 priority_score)
from data.generate_data import build_dataset, write_csv
from validation.engine import load_from_tables
from validation.models import CRITICAL, HIGH, LOW, MEDIUM, Issue

AS_OF = date(2026, 12, 1)


@pytest.fixture
def claim_record(clean_record):
    """A clean account whose claim is ready to send and has nothing wrong."""
    record = dict(clean_record)
    record.update(
        service_date=(AS_OF - timedelta(days=10)).isoformat(),
        coverage_end="2027-12-31",
        submission_date="",
        claim_id="CLM-9001",
        claim_status="not_submitted",
        requires_authorization="True",
        authorization_status="approved",
        service_description="Diagnostic imaging",
        claim_amount="1250.00",
        denial_reason="",
    )
    return record


def issue(severity, rule_id="X", category="Insurance"):
    return Issue("HF-1", rule_id, category, severity, "f", "why", "do this")


def rules(issues):
    return [i.rule_id for i in issues]


# --- Prior authorization ----------------------------------------------------
@pytest.mark.parametrize("requires, status, expected", [
    ("True", "approved", []),
    ("False", "not_required", []),
    ("True", "missing", ["MISSING_AUTHORIZATION"]),
    ("True", "", ["MISSING_AUTHORIZATION"]),
    ("True", "not_required", ["MISSING_AUTHORIZATION"]),   # contradicts the service
    ("True", "pending", ["AUTHORIZATION_PENDING"]),
])
def test_authorization_rules(claim_record, requires, status, expected):
    claim_record.update(requires_authorization=requires, authorization_status=status)
    assert rules(check_authorization(claim_record)) == expected


def test_missing_authorization_is_high_and_says_why(claim_record):
    claim_record["authorization_status"] = "missing"
    [found] = check_authorization(claim_record)
    assert found.severity == HIGH
    assert "Diagnostic imaging requires prior authorization" in found.explanation
    assert potential_consequence(found) == "Insurance claim denial or delayed reimbursement."


def test_authorization_is_skipped_when_the_data_has_no_such_column(claim_record):
    del claim_record["requires_authorization"]
    assert check_authorization(claim_record) == []


# --- Timely filing ----------------------------------------------------------
def service_days_ago(record, days):
    record["service_date"] = (AS_OF - timedelta(days=days)).isoformat()
    return record


@pytest.mark.parametrize("days_ago, expected", [
    (10, []),                                   # plenty of time
    (FILING_WINDOW_DAYS - 14, ["FILING_DEADLINE_SOON"]),
    (FILING_WINDOW_DAYS, ["FILING_DEADLINE_SOON"]),        # due today: still on time
    (FILING_WINDOW_DAYS + 1, ["FILING_DEADLINE_PASSED"]),
])
def test_filing_deadline_boundaries(claim_record, days_ago, expected):
    service_days_ago(claim_record, days_ago)
    assert rules(check_filing_deadline(claim_record, AS_OF)) == expected


def test_passed_deadline_is_critical(claim_record):
    service_days_ago(claim_record, 200)
    [found] = check_filing_deadline(claim_record, AS_OF)
    assert found.severity == CRITICAL
    assert "110 days ago" in found.explanation


@pytest.mark.parametrize("status", ["submitted", "pending", "denied", "paid"])
def test_deadline_only_applies_to_unsent_claims(claim_record, status):
    service_days_ago(claim_record, 200)["claim_status"] = status
    assert check_filing_deadline(claim_record, AS_OF) == []


def test_deadline_needs_a_usable_service_date(claim_record):
    claim_record["service_date"] = ""      # Module A reports this one
    assert days_to_deadline(claim_record, AS_OF) is None
    assert check_filing_deadline(claim_record, AS_OF) == []


# --- Earlier denial ---------------------------------------------------------
def test_prior_denial_is_low_and_quotes_the_reason(claim_record):
    claim_record.update(claim_status="denied", denial_reason="Coverage terminated")
    [found] = check_prior_denial(claim_record)
    assert found.severity == LOW
    assert "'Coverage terminated'" in found.explanation


def test_no_denial_no_issue(claim_record):
    assert check_prior_denial(claim_record) == []


# --- Risk level ------------------------------------------------------------
def test_account_takes_its_worst_issue_level():
    assert classify([issue(LOW), issue(HIGH), issue(MEDIUM)]) == HIGH
    assert classify([issue(LOW), issue(CRITICAL)]) == CRITICAL
    assert classify([]) is None


# --- Priority score ---------------------------------------------------------
def test_score_worked_example(claim_record):
    """The example from docs/claim_risk_rules.md, worked by hand."""
    service_days_ago(claim_record, FILING_WINDOW_DAYS - 5)   # 5 days left
    claim_record["claim_amount"] = "6200.00"
    score = priority_score([issue(HIGH), issue(MEDIUM)], claim_record, AS_OF)
    assert score.breakdown == {"severity": 30, "extra issues": 5,
                               "deadline": 20, "exposure": 20}
    assert score.total == 75
    assert score.explain() == "severity 30 + extra issues 5 + deadline 20 + exposure 20 = 75"


def test_extra_issue_points_are_capped(claim_record):
    score = priority_score([issue(LOW)] * 10, claim_record, AS_OF)
    assert score.breakdown["extra issues"] == 15


def test_worst_possible_account_scores_100(claim_record):
    service_days_ago(claim_record, 365)
    claim_record["claim_amount"] = "99999.00"
    assert priority_score([issue(CRITICAL)] * 4, claim_record, AS_OF).total == 100


@pytest.mark.parametrize("amount, points", [
    ("5000.00", 20), ("4999.99", 12), ("1000.00", 12), ("250.00", 6), ("249.99", 0),
])
def test_exposure_bands(claim_record, amount, points):
    claim_record["claim_amount"] = amount
    assert priority_score([issue(LOW)], claim_record, AS_OF).breakdown["exposure"] == points


def test_exposure_falls_back_to_total_charge_then_zero(claim_record):
    claim_record.update(claim_amount="", total_charge="7000.00")
    assert priority_score([issue(LOW)], claim_record, AS_OF).breakdown["exposure"] == 20
    claim_record.update(total_charge="")
    assert priority_score([issue(LOW)], claim_record, AS_OF).breakdown["exposure"] == 0


def test_no_issues_scores_zero(claim_record):
    assert priority_score([], claim_record, AS_OF).total == 0


# --- Consequences -----------------------------------------------------------
def test_consequence_by_rule_then_category_then_default():
    assert "no active coverage" in potential_consequence(issue(HIGH, "COVERAGE_EXPIRED"))
    assert "duplicate" in potential_consequence(
        issue(MEDIUM, "POSSIBLE_DUPLICATE_ACCOUNT", "Duplicate record"))
    assert potential_consequence(issue(LOW, "SOMETHING_NEW", "New category")) \
        == "Possible processing delay."


# --- Whole review -----------------------------------------------------------
def make_df(*records):
    return pd.DataFrame(records).fillna("")


def test_review_combines_module_a_and_claim_checks(claim_record):
    risky = dict(claim_record, account_id="HF-2", patient_id="P-2", first_name="Rowan",
                 date_of_birth="1975-06-01",
                 authorization_status="missing", policy_number="",
                 claim_amount="6000.00")
    results = review_claims(make_df(claim_record, risky), as_of=AS_OF)
    assert [r.account_id for r in results] == ["HF-2"]          # clean one isn't listed
    [r] = results
    assert rules(r.issues) == ["MISSING_AUTHORIZATION", "MISSING_POLICY_NUMBER"]
    assert r.risk_level == HIGH
    assert r.score.total == 30 + 5 + 0 + 20


def test_paid_claims_are_not_reviewed(claim_record):
    claim_record.update(claim_status="paid", authorization_status="missing")
    assert review_claims(make_df(claim_record), as_of=AS_OF) == []


def test_queue_is_sorted_by_score(claim_record):
    low = dict(claim_record, account_id="HF-1", claim_status="denied",
               denial_reason="Duplicate claim", patient_id="P-1")
    critical = service_days_ago(dict(claim_record, account_id="HF-2", patient_id="P-2",
                                     date_of_birth="1975-06-01",
                                     first_name="Rowan"), 200)
    results = review_claims(make_df(low, critical), as_of=AS_OF)
    assert [(r.account_id, r.risk_level) for r in results] == [("HF-2", CRITICAL),
                                                              ("HF-1", LOW)]
    assert results[0].score.total > results[1].score.total


def test_report_shows_the_fields_from_the_brief(claim_record):
    claim_record["authorization_status"] = "missing"
    df = make_df(claim_record)
    text = build_report(df, review_claims(df, as_of=AS_OF), AS_OF)
    for label in ("Account ID: HF-9001", "Potential issue:", "Risk level: High",
                  "Potential consequence:", "Recommended action:", "Status: Pending review"):
        assert label in text


def test_csv_rows_have_one_row_per_issue(claim_record):
    claim_record.update(authorization_status="pending", claim_status="denied",
                        denial_reason="Missing prior authorization")
    [r] = review_claims(make_df(claim_record), as_of=AS_OF)
    rows = r.to_rows()
    assert [row["rule_id"] for row in rows] == ["AUTHORIZATION_PENDING", "PRIOR_DENIAL"]
    assert {row["account_risk_level"] for row in rows} == {MEDIUM}


# --- Against the generator's answer key ------------------------------------
@pytest.mark.parametrize("count, seed", [(500, 42), (500, 7), (1000, 55)])
def test_every_planted_missing_authorization_is_caught(tmp_path, count, seed):
    data = build_dataset(count, seed)
    for name in ("patients", "accounts", "insurance", "claims"):
        write_csv(tmp_path / f"{name}.csv", getattr(data, name))
    df = load_from_tables(tmp_path)
    results: dict[str, AccountRisk] = {r.account_id: r
                                       for r in review_claims(df, as_of=date(2026, 12, 1))}
    status = dict(zip(df["account_id"], df["claim_status"]))

    planted = {row["account_id"]: row["detail"] for row in data.planted
               if row["issue_type"] == "missing_authorization"}
    for account, detail in planted.items():
        if status[account] == "paid":
            assert account not in results     # nothing left to prevent
            continue
        expected = "AUTHORIZATION_PENDING" if detail.endswith("pending") \
            else "MISSING_AUTHORIZATION"
        assert expected in rules(results[account].issues), account

    # ...and no account the generator left alone gets an authorization flag.
    auth_flagged = {a for a, r in results.items()
                    if {"MISSING_AUTHORIZATION", "AUTHORIZATION_PENDING"} & set(rules(r.issues))}
    assert auth_flagged <= set(planted)


def test_sample_data_has_a_realistic_spread_of_filing_deadlines():
    """Unsent claims are recent visits, so only a handful are near or past due."""
    results = review_claims(load_from_tables("data/sample_data"), as_of=date(2026, 12, 1))
    found = [i.rule_id for r in results for i in r.issues]
    assert 0 < found.count("FILING_DEADLINE_PASSED") < 20
    assert 0 < found.count("FILING_DEADLINE_SOON") < 20
