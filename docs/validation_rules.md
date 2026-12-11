# Validation rules (Module A)

Every rule below is **implemented and tested** in this milestone. Each flagged
issue carries: account ID, rule ID, category, severity, field, a plain-English
explanation of *why* it was flagged, a recommended action, and a status
(`Requires review`).

Severities follow the project brief: **High** = likely to cause a processing
problem, **Medium** = incomplete or inconsistent information requiring review.
No rule in this milestone is Critical or Low yet; those arrive with the claim
risk engine (Module B).

| Rule ID | Category | Severity | Fires when | Code |
|---|---|---|---|---|
| MISSING_FIRST_NAME / MISSING_LAST_NAME | Missing information | Medium | Name is blank or only spaces | `patient_validation.check_missing_registration` |
| MISSING_DATE_OF_BIRTH | Missing information | Medium | DOB is blank | same |
| MISSING_SERVICE_DATE | Missing information | High | Service date is blank | same |
| MISSING_TOTAL_CHARGE | Missing information | High | Total charge is blank | `check_missing_billing` |
| MISSING_BILLING_ADDRESS | Missing information | Medium | Billing address is blank | same |
| MISSING_BILLING_CODE | Missing information | High | Billing code is blank (only checked when the dataset has a `billing_code` column) | same |
| INVALID_DATE_FORMAT | Data consistency | Medium | A date is present but not a real `YYYY-MM-DD` date | `check_date_formats` |
| DOB_AFTER_SERVICE_DATE | Data consistency | High | Date of birth is later than the service date | `check_conflicting_dates` |
| CLAIM_BEFORE_SERVICE_DATE | Data consistency | High | The claim's submission date is earlier than the service date (only when claim data is loaded) | `check_claim_dates` |
| INVALID_AMOUNT | Financial | Medium | Charge or balance is not a number | `check_financial_values` |
| NEGATIVE_AMOUNT | Financial | High | Charge or balance is below zero | same |
| BALANCE_EXCEEDS_CHARGE | Financial | Medium | Outstanding balance > total charge | same |
| MISSING_INSURANCE_PROVIDER | Insurance | High | Provider is blank | `insurance_validation.check_missing_insurance` |
| MISSING_POLICY_NUMBER | Insurance | Medium | Policy number is blank | same |
| MISSING_SUBSCRIBER_ID | Insurance | Medium | Subscriber ID is blank | same |
| INVALID_POLICY_FORMAT | Insurance | Medium | Policy number isn't 3 capital letters + 9 digits (a **simulated** format, not a real payer rule) | `check_policy_number_format` |
| COVERAGE_DATES_REVERSED | Insurance | High | Coverage start is after coverage end | `check_coverage_period` |
| COVERAGE_EXPIRED | Insurance | High | Coverage ended before the service date | same |
| SERVICE_BEFORE_COVERAGE | Insurance | High | Service date is before coverage started | same |
| POSSIBLE_DUPLICATE_PATIENT | Duplicate record | Medium | Same first name + last name + DOB (case/space-insensitive) under different patient IDs | `duplicate_detection.find_duplicate_patients` |
| POSSIBLE_DUPLICATE_ACCOUNT | Duplicate record | Medium | Same service date + total charge on 2+ accounts that share a patient ID **or** a date of birth (catches re-registrations where the name was mistyped) | `find_duplicate_accounts` |

## Design decisions

- **One rule, one reason.** A blank policy number is reported as missing, not
  also as badly formatted, so reviewers aren't shown the same problem twice.
- **Coverage is inclusive.** A service on the last day of coverage is covered.
- **Duplicates are candidates, not facts.** Two real people can share a name and
  birthday, so duplicates go to manual review.
- **Data is read as text** (`dtype=str`), so the engine sees values exactly as
  entered and policy numbers aren't turned into numbers.
- **One data source.** `data/generate_data.py` writes one CSV per database
  table. `load_from_tables()` joins `patients.csv`, `accounts.csv`,
  `insurance.csv` and `claims.csv` into one row per account, the same way a SQL
  query on the schema will. `load_accounts()` still reads a single pre-joined
  CSV; the report picks the right one automatically (folder vs file).
- **Tested against an answer key.** The generator records every error it plants
  in `planted_issues.csv`. `tests/test_engine_seeded_data.py` checks that the
  engine finds each one and flags nothing else, on the committed sample data and
  on freshly generated datasets with other seeds.
- **Money uses `Decimal`**, not `float`, to avoid rounding errors.

## Planned, not implemented yet

- Missing prior authorization and documentation indicators (Module B). The
  generator already plants 7% missing-authorization cases; the answer-key test
  checks that Module A leaves them alone until Module B handles them.
- Mismatches between account and separate insurance records (needs the PostgreSQL schema).
- Risk scoring and prioritization (Module B).
