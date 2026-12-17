# HealthFlow database design (draft v0.1)

All data is synthetic. This is a learning/portfolio design, not a production or compliance-reviewed system.

## Status

| Part | Status |
|---|---|
| `data/generate_data.py` (500 fictional accounts, planted errors) | Implemented |
| `database/schema.sql` (8 tables, keys, checks, indexes) | Implemented, loads cleanly on PostgreSQL 16 |
| `database/load_sample_data.sql` | Implemented |
| `users.work_start` / `work_end` (configured working hours) | Implemented, used by the outside-hours alert |
| `audit_logs.action` and `audit_logs.source` columns | Implemented in the schema; the API writes the same fields to `logs/audit_log.jsonl` today |
| Password hashing for `users` | Implemented in the API (Argon2id, in memory); `users.csv` deliberately has no hashes. See [security_design.md](security_design.md) |
| `validation_issues`, `audit_logs`, `account_review_history` rows | Planned (the API keeps these in memory or in a file for now) |

## Tables

- **patients**: one fictional person. `date_of_birth` is nullable because a missing DOB is one of the planted errors.
- **patient_accounts**: one billable visit per row, linked to a patient. Holds charge, balance, status, whether the service needs prior authorization, and `resolved_at` (when a resolved or closed account was finished; used for the dashboard's average time to resolve).
- **insurance**: coverage on file for a patient (provider, policy number, subscriber, coverage dates).
- **claims**: the bill to the insurer for an account, with claim and authorization status.
- **users**: staff logins with role `employee`, `supervisor` or `admin`, account status (`active`, `disabled`, `locked`) and configured working hours.
- **validation_issues**: problems the validation engine finds, with severity Critical/High/Medium/Low.
- **audit_logs**: append-only record of who did what, when, from where, and whether it worked. `event_details` holds allow-listed details only, never patient values.
- **account_review_history**: each status change a reviewer makes, with notes.

## Key decisions

1. **Bad data is allowed in, then flagged.** Fields like `policy_number` and `total_charge` are nullable. If the database rejected them, the validation module would have nothing to find.
2. **Readable string IDs** (`HF-1001`, `P-10001`) for business records, matching the brief's examples. Internal tables (`users`, `audit_logs`) use auto-numbered IDs.
3. **CHECK constraints for fixed lists** (roles, statuses, severities) instead of lookup tables, to keep the first version small.
4. **Indexes follow the queries we expect**: name + DOB for duplicate detection, status and service date for dashboards, user + time for security monitoring.

## Planted errors (500 accounts, seed 42)

| Issue | Accounts | Share |
|---|---|---|
| missing_insurance | 50 | 10% |
| expired_coverage | 40 | 8% |
| missing_authorization | 35 | 7% |
| duplicate_account | 25 | 5% |
| incomplete_billing | 25 | 5% |
| invalid_policy_format | 15 | 3% |
| conflicting_dates | 10 | 2% |
| missing_date_of_birth | 10 | 2% |
| no planted issue | 290 | 58% |

Each bad account has exactly one planted issue, and `data/sample_data/planted_issues.csv` is the answer key the validation tests can check against. These rates are testing targets from the project brief, not real healthcare statistics.

`planted_issues.csv` has four columns: `account_id`, `issue_type`, `detail` and
`related_account_id`. The last one is filled only for duplicates and names the
original account the duplicate was copied from, so tests can check that both
accounts get flagged. It is an answer key for testing, so it is not loaded into
the database.
