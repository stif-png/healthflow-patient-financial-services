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
| 4. Security (Module D) | Login, role-based access, audit logs, suspicious-activity alerts, FastAPI backend | ✅ Done |
| 5. Operations dashboard (Module C) | Streamlit KPIs, charts, insights, review queue, filters | ✅ Done |
| 6. Testing and docs | Full test suite, security testing report, architecture diagram | ⚪ Planned |
| 7. Portfolio presentation | Demo, screenshots, limitations | ⚪ Planned |

A few placeholder files are still marked **PLANNED** (for example `backend/database.py`, the PostgreSQL connection) so the final layout is visible. They do not do anything yet.

## Modules

- **A. Record validation (implemented)**: flags missing, inconsistent, expired or duplicate account data and explains why each record was flagged and what to do next. Rules: [docs/validation_rules.md](docs/validation_rules.md).
- **B. Claim-denial risk (implemented)**: a simulated pre-submission review. Adds prior-authorization, filing-deadline and prior-denial checks to Module A's findings, classifies each account as Critical, High, Medium or Low using documented rules (no black-box AI), and ranks accounts with a transparent 0 to 100 priority score. Rules and scoring: [docs/claim_risk_rules.md](docs/claim_risk_rules.md).
- **C. Operations dashboard (implemented)**: a Streamlit page for supervisors and analysts that turns Module A and B results into the brief's ten headline metrics, seven charts, plain-English insights, an open-workload table and a prioritized review queue, with filters for service date, account status, issue category and risk level. Definitions: [docs/dashboard_metrics.md](docs/dashboard_metrics.md).
- **D. Security and access monitoring (implemented)**: a FastAPI backend with login (Argon2id password hashing, lockout, expiring session tokens), role-based access control for employees, supervisors and administrators enforced on every route, an append-only audit log that keeps sensitive values out, and five rule-based suspicious-activity alerts for human review. Design and limitations: [docs/security_design.md](docs/security_design.md).

## Tech stack

Python, FastAPI, PostgreSQL (via SQLAlchemy), Streamlit, Pandas, Pydantic and Pytest, plus argon2-cffi for password hashing. What works today uses Python, Pandas, FastAPI with Pydantic, Streamlit (its charts use Altair, which Streamlit installs) and Pytest. The API reads the CSV files; connecting it to PostgreSQL through SQLAlchemy is planned.

## Project layout

```
healthflow-patient-financial-services/
├── data/             generate_data.py (the one source of synthetic data) and sample_data/
├── database/         schema.sql and load_sample_data.sql for PostgreSQL
├── validation/       Module A: checks, engine and report (implemented)
├── claims/           Module B: claim review, risk scoring and report (implemented)
├── security/         Module D: authentication, authorization, audit logging, anomaly detection, demo (implemented)
├── backend/          FastAPI app: routes, request schemas, account service (implemented; PostgreSQL connection planned)
├── dashboard/        Module C: metrics.py (numbers) and app.py (Streamlit page) (implemented)
├── tests/            Pytest tests
├── docs/             Database design, validation rules, claim risk rules, dashboard metrics, security design; architecture and testing docs to come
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

### Open the operations dashboard

```bash
streamlit run dashboard/app.py                # opens http://localhost:8501 in your browser
```

![HealthFlow operations dashboard on the synthetic sample data](docs/images/dashboard.png)

Use the sidebar to filter by service date, account status, issue category and risk level; every tile, chart and table updates together. The "How these numbers are defined" section at the bottom of the page explains each metric.

### Run the secure API (Module D)

First set a local demo password in `.env` (at least 12 characters, made up just for this):

```bash
# in .env
HEALTHFLOW_DEMO_PASSWORD=pick-your-own-demo-passphrase
```

`users.csv` has no password hashes on purpose, so this value is what every sample user (`employee1`..`employee5`, `supervisor1`, `supervisor2`, `admin1`) logs in with on your machine. `employee6` is disabled.

```bash
uvicorn backend.main:app --reload             # API on http://localhost:8000
# open http://localhost:8000/docs to log in and try every endpoint in the browser
```

Or from a terminal:

```bash
TOKEN=$(curl -s -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"employee1","password":"pick-your-own-demo-passphrase"}' | python -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
curl -s localhost:8000/accounts/HF-1133 -H "Authorization: Bearer $TOKEN"   # allowed: employees work accounts
curl -s localhost:8000/audit-logs -H "Authorization: Bearer $TOKEN"         # 403: only admins read the audit log
```

| Role | Can | Cannot |
|---|---|---|
| employee | list and open accounts, move them through review (`/accounts`) | dashboard, exports, activity, audit log, admin |
| supervisor | everything an employee can, plus `/dashboard/summary`, `/reports/accounts.csv`, `/activity` | audit log, alerts, user management |
| admin | `/audit-logs`, `/security/alerts`, `/users`, `/roles`, `/settings/detection` | patient accounts (least privilege) |

### See the security monitoring in action

```bash
python -m security.demo
```

This plays a simulated day through the real API in memory (no server, nothing saved) and prints the audit log summary and the alerts it raised:

```
[High] LARGE_EXPORT  2026-12-01T11:00:00  user: supervisor1
  What happened: supervisor1 exported 300 account records in one download.
  Why flagged:   Export of 300 records (Medium from 100, High from 250).
  Next step:     Confirm the export was for an approved report or audit.

[High] REPEATED_FAILED_LOGINS  2026-12-01T09:31:40  user: employee2
  What happened: 5 failed login attempts for employee2.
  Why flagged:   5 failed logins within 15 minutes (threshold 5).
  Next step:     Contact the user through a known channel to confirm whether it was them.
```

Alerts are indicators for human review, not proof of wrongdoing.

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

6. **`dashboard/metrics.py`** (Module C) runs Modules A and B once and builds two pandas tables, one row per account and one row per issue, then computes every metric, chart table and insight from them. **`dashboard/app.py`** only draws what `metrics.py` returns, so **`tests/test_dashboard.py`** can check the dashboard's numbers on a small hand-made dataset without opening a browser.
7. **`backend/main.py`** (Module D) is the FastAPI app. Every protected route first runs **`backend/dependencies.py`**: find the session for the bearer token (**`security/authentication.py`**), then check the role's permission (**`security/authorization.py`**). Routes write to **`security/audit_logging.py`**, and **`security/anomaly_detection.py`** reads that log to raise alerts. **`tests/test_security.py`** tests the pieces; **`tests/test_api.py`** tests them through the API, including every route as every role.

### Module C: implemented vs planned

| Implemented | Planned |
|---|---|
| Ten headline metrics from the brief, including average time to resolve | Login and role-based views (the Module D API is ready; the dashboard does not use it yet) |
| Seven charts: processing overview, data-quality issues, claim-denial risk, status breakdown, monthly flagged trend, resolution time, simulated financial exposure | Reading from PostgreSQL through the FastAPI backend instead of the CSV files |
| Insights that answer the brief's operational questions in plain English | Updating an account's status from the dashboard (audit-logged) |
| Open-workload table and prioritized review queue with score breakdown | Comparing periods (for example, this month vs last month) |
| Filters: service date, account status, issue category, risk level | |

### Module D: implemented vs planned

| Implemented | Planned |
|---|---|
| Login with Argon2id hashing, identical errors for unknown user and wrong password, lockout after 5 failures | Users, sessions, review history and the audit log stored in PostgreSQL |
| Session tokens stored as SHA-256 digests, 30-minute idle timeout, logout | Password change/reset and multi-factor authentication |
| Backend RBAC on every route; denied attempts logged; tests call every route as every role | Account review assignments (employees see only their assigned accounts) |
| Account review workflow with required reasons for resolve/close, and review history | Login screen and role-based views in the Streamlit dashboard |
| Append-only audit log (12 event types) with allow-listed details, saved to `logs/audit_log.jsonl` | Saving alerts and tracking their review |
| Alerts: excessive lookups, repeated failed logins, restricted-access attempts, large exports, outside working hours | HTTPS/TLS and encryption at rest for a deployment |
| Admin: users, roles, unlock/disable, alert thresholds; Pydantic input validation; masked policy numbers | Rate limiting by IP address |

The API keeps account status changes in memory, so they reset when it restarts and never change the CSV files. See [docs/security_design.md](docs/security_design.md#limitations) for every known limitation.

The sample data's account statuses are random and `resolved_at` is simulated (see [docs/dashboard_metrics.md](docs/dashboard_metrics.md)), so the dashboard shows how the analysis works, not real department patterns.

## Security notes

- Secrets live in `.env`, which git ignores. Only `.env.example`, with placeholder values, is committed. No passwords or password hashes are in the repository.
- Passwords are hashed with Argon2id; permissions are enforced by the backend, not by hiding buttons.
- The audit log records who did what and when, without sensitive patient values, and is ignored by git (`logs/`).
- Database access will use parameterized queries through SQLAlchemy when the API moves to PostgreSQL.
- Full design, alert rules and limitations: [docs/security_design.md](docs/security_design.md).

## License

[MIT](LICENSE). The data in this repository is synthetic; the license does not make HealthFlow suitable for use with real patient data.
