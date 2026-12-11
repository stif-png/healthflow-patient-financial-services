# HealthFlow: Patient Financial Services Intelligence & Security Platform

HealthFlow is an independent portfolio and learning project. It simulates an internal tool that Patient Financial Services (PFS) staff could use to find errors in patient financial accounts, spot likely insurance claim denials before submission, monitor department workload, and protect sensitive data with access controls and audit logging.

> **Synthetic data only.** Every name, identifier, policy and dollar amount in this project is fictional. No real patient information or protected health information (PHI) is used.
>
> **Not a production or compliant system.** HealthFlow applies some security practices inspired by the HIPAA Security Rule (access control, audit controls, authentication), but it is **not** HIPAA-compliant or approved for use with real patient data.
>
> **Independent work.** This project is inspired by general healthcare administrative workflows. It does not represent any hospital's internal systems or proprietary processes.

## Project status

The project is built in phases. This table is updated as work is finished, and only lists something as done once it works and has tests.

| Phase | What it delivers | Status |
|---|---|---|
| 1. Foundation | Repo, environment, PostgreSQL schema, synthetic dataset generator | ✅ Done |
| 2. Validation engine (Module A) | Missing info, insurance, duplicate and consistency checks, plus a readable report | ✅ Done |
| 3. Claim risk detection (Module B) | Missing authorization, filing deadlines, rule-based risk levels, account priority score | ✅ Done |
| 4. Security (Module D) | Login, role-based access, audit logs, suspicious-activity alerts | ⚪ Planned |
| 5. Operations dashboard (Module C) | Streamlit KPIs, review queue, filters | ⚪ Planned |
| 6. Testing and docs | Full test suite, security testing report, architecture diagram | ⚪ Planned |
| 7. Portfolio presentation | Demo, screenshots, limitations | ⚪ Planned |

Folders for planned phases (`backend/`, `dashboard/`, `security/`) contain placeholder files marked **PLANNED** so the final layout is visible. They do not do anything yet.

## Modules

- **A. Record validation (implemented)**: flags missing, inconsistent, expired or duplicate account data and explains why each record was flagged and what to do next. Rules: [docs/validation_rules.md](docs/validation_rules.md).
- **B. Claim-denial risk (implemented)**: a simulated pre-submission review. Adds prior-authorization, filing-deadline and prior-denial checks to Module A's findings, classifies each account as Critical, High, Medium or Low using documented rules (no black-box AI), and ranks accounts with a transparent 0 to 100 priority score. Rules and scoring: [docs/claim_risk_rules.md](docs/claim_risk_rules.md).
- **C. Operations dashboard (planned)**: metrics and charts for supervisors and analysts.
- **D. Security and access monitoring (planned)**: backend-enforced roles (employee, supervisor, administrator), audit logging, and alerts for unusual activity.

## Tech stack

Python, FastAPI, PostgreSQL (via SQLAlchemy), Streamlit, Pandas, Pydantic and Pytest. What works today uses only Python, Pandas and Pytest; the rest is installed now so the environment does not change later.

## Project layout

```
healthflow-patient-financial-services/
├── data/             generate_data.py (the one source of synthetic data) and sample_data/
├── database/         schema.sql and load_sample_data.sql for PostgreSQL
├── validation/       Module A: checks, engine and report (implemented)
├── claims/           Module B: claim review, risk scoring and report (implemented)
├── security/         Module D: authentication, authorization, audit logging, anomaly detection (planned)
├── backend/          FastAPI app (planned)
├── dashboard/        Streamlit app (planned)
├── tests/            Pytest tests
├── docs/             Database design, validation rules, claim risk rules; architecture, security and testing docs to come
├── requirements.txt
├── .env.example
└── .gitignore
```

## Getting started

Requires Python 3.11 or newer. PostgreSQL is only needed if you want to load the data into a database.

```bash
# 1. Get the code
git clone https://github.com/stif-png/healthflow-patient-financial-services.git
cd healthflow-patient-financial-services

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Create your local settings file (needed from the database step on)
cp .env.example .env

# 5. Run the tests
pytest
```

### Generate data and run the validation report

```bash
python data/generate_data.py                  # 500 accounts, seed 42 -> data/sample_data/*.csv
python data/generate_data.py --accounts 1000 --seed 7 --out /tmp/hf_data   # a different dataset

python -m validation.report                   # summary + the 10 highest-priority accounts
python -m validation.report --limit 0 --csv reports/issues.csv   # every issue, also saved to CSV
python -m validation.report /tmp/hf_data      # validate any generated folder
```

### Run the claim-denial risk report

```bash
python -m claims.report                       # review queue, highest priority first
python -m claims.report --limit 0 --csv reports/claim_risk.csv   # every account, one CSV row per issue
python -m claims.report --as-of 2027-01-15    # pretend it is another day (filing deadlines move)
```

Example entry:

```
Account ID: HF-1133   Claim: CLM-30133 (denied)
Risk level: High   Priority score: severity 30 + extra issues 5 + deadline 0 + exposure 20 = 55
  Potential issue: Outpatient procedure requires prior authorization, but none is on file (status: 'missing').
    Rule: MISSING_AUTHORIZATION   Risk level: High
    Potential consequence: Insurance claim denial or delayed reimbursement.
    Recommended action: Verify authorization requirements and confirm documentation before claim submission.
  Potential issue: The payer already denied this claim ('Missing prior authorization').
    Rule: PRIOR_DENIAL   Risk level: Low
    Potential consequence: Repeat denial if the original problem is not corrected.
    Recommended action: Confirm the denial reason has been fixed before resubmitting or appealing.
  Status: Pending review
```

The default sample data (seed 42) is committed, so you can browse `data/sample_data/` on GitHub without running anything.

### Load the data into PostgreSQL (optional)

```bash
createdb healthflow
psql -d healthflow -f database/schema.sql
psql -d healthflow -f database/load_sample_data.sql
```

See [docs/database_design.md](docs/database_design.md) for the tables and design decisions.

## How the pieces fit together

1. **`data/generate_data.py`** builds clean fictional accounts, then deliberately breaks some of them at the rates in the brief (10% missing insurance, 8% expired coverage, 7% missing authorization, 5% incomplete billing, 5% duplicates, and a few other discrepancies). It writes one CSV per database table plus `planted_issues.csv`, an answer key of which account got which error.
2. **`validation/engine.py`** joins those CSVs into one row per account (the same join a SQL query would do) and runs every check. Single-record checks live in `patient_validation.py` and `insurance_validation.py`; checks that compare records live in `duplicate_detection.py`.
3. Every finding is an **`Issue`** (`validation/models.py`) with a severity, a plain-English reason and a recommended next step.
4. **`tests/test_engine_seeded_data.py`** checks the engine against the answer key: every planted error is found and no clean account is flagged, on the committed data and on freshly generated datasets. Missing authorization is planted but deliberately left for Module B.
5. **`claims/claim_review.py`** (Module B) takes Module A's issues, adds claim-only checks (prior authorization, filing deadline, earlier denials), skips claims that are already paid, and hands each account to **`claims/risk_scoring.py`** for its risk level and priority score. **`tests/test_claims.py`** checks the rules, the score arithmetic and the answer key.

## Security notes

- Secrets live in `.env`, which git ignores. Only `.env.example`, with placeholder values, is committed.
- Database access will use parameterized queries through SQLAlchemy.
- Logs will record who did what and when, without sensitive patient values.

## License

[MIT](LICENSE). The data in this repository is synthetic; the license does not make HealthFlow suitable for use with real patient data.
