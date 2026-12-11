"""Run every check over a set of accounts and collect the results."""
from pathlib import Path

import pandas as pd

from . import duplicate_detection, insurance_validation, patient_validation
from .models import SEVERITY_ORDER, Issue

# Checks that look at ONE record at a time.
RECORD_CHECKS = [
    patient_validation.check_missing_registration,
    patient_validation.check_missing_billing,
    patient_validation.check_date_formats,
    patient_validation.check_conflicting_dates,
    patient_validation.check_claim_dates,
    patient_validation.check_financial_values,
    insurance_validation.check_missing_insurance,
    insurance_validation.check_policy_number_format,
    insurance_validation.check_coverage_period,
]

# Checks that compare records with each other.
TABLE_CHECKS = [
    duplicate_detection.find_duplicate_patients,
    duplicate_detection.find_duplicate_accounts,
]


def load_accounts(path) -> pd.DataFrame:
    """Read the accounts CSV with every column as text.

    dtype=str + keep_default_na=False stops pandas from "helpfully" turning
    policy numbers into numbers or blanks into NaN, so validation sees the
    data exactly as it was entered.
    """
    return pd.read_csv(Path(path), dtype=str, keep_default_na=False)


def load_from_tables(folder) -> pd.DataFrame:
    """Build one row per account from the generator's separate CSVs.

    data/generate_data.py writes the data the way the database stores it:
    patients.csv, accounts.csv, insurance.csv and (optionally) claims.csv.
    Checks work on one flat record, so we join them here:

      accounts --patient_id--> patients and insurance
      accounts --account_id--> claims

    LEFT joins keep every account even when a patient, insurance or claim
    row is missing, so those gaps show up as blank fields and get flagged.
    """
    folder = Path(folder)
    read = lambda name: pd.read_csv(folder / name, dtype=str, keep_default_na=False)
    patients = read("patients.csv").rename(columns={"address": "billing_address"})
    insurance = (read("insurance.csv")
                 .rename(columns={"provider_name": "insurance_provider"})
                 .drop_duplicates("patient_id"))   # first policy per patient
    merged = (read("accounts.csv")
              .merge(patients, on="patient_id", how="left")
              .merge(insurance, on="patient_id", how="left"))
    if (folder / "claims.csv").exists():
        claims = read("claims.csv").drop_duplicates("account_id")  # first claim per account
        merged = merged.merge(claims, on="account_id", how="left")
    return merged.fillna("")


def validate_accounts(df: pd.DataFrame) -> list[Issue]:
    issues: list[Issue] = []
    for record in df.to_dict(orient="records"):
        for check in RECORD_CHECKS:
            issues.extend(check(record))
    for check in TABLE_CHECKS:
        issues.extend(check(df))
    # Most serious first, then by account so the report is easy to scan.
    issues.sort(key=lambda i: (SEVERITY_ORDER[i.severity], i.account_id, i.rule_id))
    return issues
