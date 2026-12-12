"""Tests for Module C's numbers (dashboard/metrics.py).

The Streamlit page only draws these tables, so testing them tests what the
dashboard shows. A tiny hand-made dataset keeps the expected numbers easy to
work out on paper.
"""
from datetime import date

import pandas as pd
import pytest

from dashboard import metrics as m
from data.generate_data import build_dataset

AS_OF = date(2026, 12, 1)


def account(account_id, patient_id, **overrides):
    """One clean, fully filled-in account row (already joined, like the engine does)."""
    row = {
        "account_id": account_id, "patient_id": patient_id,
        "first_name": f"First{account_id[-1]}", "last_name": f"Last{account_id[-1]}",
        "date_of_birth": f"1980-01-0{account_id[-1]}", "phone": "555-0101",
        "billing_address": f"{account_id[-1]} Elm St, Fairview",
        "service_date": "2026-10-10", "billing_code": "SVC-100",
        "service_description": "Office visit", "requires_authorization": "False",
        "account_status": "open", "total_charge": "200.00", "outstanding_balance": "200.00",
        "created_at": "2026-10-10T00:00:00", "resolved_at": "",
        "insurance_provider": "Bluepine Health Plan", "policy_number": "BPH123456789",
        "subscriber_id": "SUB-123456", "coverage_start": "2025-01-01", "coverage_end": "2027-12-31",
        "claim_id": f"CLM-{account_id[-1]}", "submission_date": "2026-10-15",
        "claim_status": "submitted", "authorization_status": "not_required",
        "claim_amount": "200.00", "denial_reason": "",
    }
    row.update(overrides)
    return row


@pytest.fixture
def small():
    rows = [
        # 1: clean and resolved in 10 days.
        account("HF-1", "P-1", account_status="resolved", resolved_at="2026-10-20T00:00:00"),
        # 2: missing insurance provider (Module A, Insurance), still open.
        account("HF-2", "P-2", insurance_provider=""),
        # 3: missing billing code (Module A, Missing information), closed after 4 days.
        account("HF-3", "P-3", billing_code="", account_status="closed",
                resolved_at="2026-10-14T00:00:00"),
        # 4: needs authorization but none on file (Module B only), under review.
        account("HF-4", "P-4", requires_authorization="True", authorization_status="missing",
                account_status="under_review", service_date="2026-09-05",
                created_at="2026-09-05T00:00:00", claim_amount="6000.00"),
    ]
    return m.build_dashboard_data(pd.DataFrame(rows), as_of=AS_OF)


def test_kpis_on_hand_made_data(small):
    k = m.kpis(small)
    assert k == {
        "processed": 4, "reviewed": 3, "missing_info": 1, "insurance": 1,
        "claim_risk": 3, "duplicates": 0, "needs_review": 2, "cleared": 1,
        "resolved": 2, "avg_days_to_resolve": 7.0,   # (10 + 4) / 2
    }


def test_module_b_issues_are_added_once(small):
    rules = small.issues.groupby("account_id")["rule_id"].apply(list).to_dict()
    assert rules["HF-4"] == ["MISSING_AUTHORIZATION"]
    assert rules["HF-2"] == ["MISSING_INSURANCE_PROVIDER"]   # not repeated by Module B
    assert "HF-1" not in rules


def test_risk_distribution_keeps_fixed_order(small):
    dist = m.risk_distribution(small)
    assert list(dist["risk_level"]) == ["Critical", "High", "Medium", "Low"]
    assert dist["accounts"].sum() == 3


def test_status_breakdown_lists_every_status(small):
    sb = m.status_breakdown(small)
    assert list(sb["account_status"]) == m.ACCOUNT_STATUSES
    assert dict(zip(sb["account_status"], sb["accounts"])) == {
        "open": 1, "pending_review": 0, "under_review": 1, "resolved": 1, "closed": 1}


def test_filters(small):
    by_status = m.apply_filters(small, statuses=["open"])
    assert list(by_status.accounts["account_id"]) == ["HF-2"]

    by_category = m.apply_filters(small, categories=["Insurance"])
    assert list(by_category.accounts["account_id"]) == ["HF-2"]
    assert set(by_category.issues["category"]) == {"Insurance"}

    by_date = m.apply_filters(small, start=date(2026, 9, 1), end=date(2026, 9, 30))
    assert list(by_date.accounts["account_id"]) == ["HF-4"]

    by_risk = m.apply_filters(small, risk_levels=[m.NO_RISK])
    assert list(by_risk.accounts["account_id"]) == ["HF-1"]

    assert m.kpis(m.apply_filters(small))["processed"] == 4   # no filters = everything


def test_empty_filter_result_does_not_crash(small):
    empty = m.apply_filters(small, statuses=["pending_review"])
    assert m.kpis(empty)["processed"] == 0
    assert m.kpis(empty)["avg_days_to_resolve"] is None
    assert m.insights(empty) == ["No accounts match the current filters."]
    assert m.review_queue(empty).empty
    assert m.monthly_trend(empty).empty


def test_review_queue_is_open_flagged_accounts_by_priority(small):
    q = m.review_queue(small)
    assert list(q["account_id"]) == ["HF-4", "HF-2"]   # HF-4: High + $6,000 exposure
    assert q["priority_score"].is_monotonic_decreasing
    assert q.loc[0, "top_issue"] == "MISSING_AUTHORIZATION"


def test_open_workload_counts_only_unresolved_accounts(small):
    open_rules = set(m.issues_by_rule(small, open_only=True)["rule_id"])
    assert "MISSING_BILLING_CODE" not in open_rules   # HF-3 is closed
    assert open_rules == {"MISSING_INSURANCE_PROVIDER", "MISSING_AUTHORIZATION"}


def test_monthly_trend_skips_the_partial_as_of_month():
    rows = [account("HF-1", "P-1", service_date="2026-11-03"),
            account("HF-2", "P-2", service_date="2026-12-01", insurance_provider="")]
    data = m.build_dashboard_data(pd.DataFrame(rows), as_of=AS_OF)
    trend = m.monthly_trend(data)
    assert list(trend["month"]) == [pd.Timestamp("2026-11-01")]
    assert len(m.monthly_trend(data, complete_only=False)) == 2


def test_exposure_counts_only_at_risk_claims(small):
    exp = m.exposure_by_risk(small).set_index("risk_level")
    assert exp.loc["High", "exposure"] == 6000.0 + 200.0 + 200.0   # HF-4, HF-2, HF-3
    assert exp["exposure"].sum() == 6400.0                          # HF-1 is clean


def test_committed_sample_data_loads():
    data = m.load_dashboard_data()
    k = m.kpis(data)
    assert k["processed"] == 500
    assert k["cleared"] + int(data.accounts["is_flagged"].sum()) == 500
    assert k["duplicates"] == 50          # 5% planted duplicates, each flagged
    assert 0 < k["avg_days_to_resolve"] <= 45
    assert len(m.insights(data)) >= 4


def test_generator_resolution_dates_are_consistent():
    accounts = pd.DataFrame(build_dataset(200, seed=3).accounts)
    done = accounts["account_status"].isin(["resolved", "closed"])
    assert (accounts.loc[~done, "resolved_at"] == "").all()
    resolved = pd.to_datetime(accounts.loc[done, "resolved_at"])
    created = pd.to_datetime(accounts.loc[done, "created_at"])
    assert (resolved >= created).all()
    assert (resolved <= pd.Timestamp(AS_OF)).all()
