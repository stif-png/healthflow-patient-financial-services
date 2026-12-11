import pytest


@pytest.fixture
def clean_record():
    """A fully valid synthetic account. Tests copy it and break ONE thing."""
    return {
        "account_id": "HF-9001",
        "patient_id": "P-90001",
        "first_name": "Avery",
        "last_name": "Lockwood",
        "date_of_birth": "1980-02-14",
        "billing_address": "12 Maple Ave, Fairview, ZZ",
        "service_date": "2026-03-10",
        "total_charge": "1250.00",
        "outstanding_balance": "250.00",
        "insurance_provider": "Bluepoint Health Plan",
        "policy_number": "BLU123456789",
        "subscriber_id": "SUB-123456",
        "coverage_start": "2025-01-01",
        "coverage_end": "2026-12-31",
        "submission_date": "2026-03-15",
    }
