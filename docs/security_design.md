# Security design (Module D)

This page explains how HealthFlow protects its (synthetic) data: who can log
in, what each role may do, what gets recorded, and which activity raises an
alert. It also lists what is **not** done yet, because a security design is
only honest if its limits are written down.

> HealthFlow is a learning and portfolio project that uses synthetic data only.
> Some controls below are inspired by HIPAA Security Rule principles (access
> control, audit controls, authentication, integrity). Implementing selected
> controls does **not** make HealthFlow HIPAA-compliant, and it is not approved
> for real patient data.

Code: `security/` (the building blocks) and `backend/` (the FastAPI app that
enforces them). Tests: `tests/test_security.py` and `tests/test_api.py`.
Walk-through: `python -m security.demo`.

## Implemented vs planned

| Implemented (with tests) | Planned |
|---|---|
| Login with Argon2id password hashing, generic error messages, equal-time checks for unknown usernames | Storing users, sessions and the audit log in PostgreSQL (tables exist in `database/schema.sql`) |
| Account lockout after 5 wrong passwords; admin unlock | Password change and reset flows |
| Random session tokens, stored only as SHA-256 digests, 30-minute idle timeout, logout | Multi-factor authentication |
| Backend RBAC for employee, supervisor, admin on every route (deny by default) | Account review assignments (supervisors assign accounts to employees; employees only see their own) |
| Append-only audit log with allow-listed details, JSON Lines file | Editing the permission matrix at runtime (roles are fixed in code today) |
| Five suspicious-activity rules with severity, reason and investigation steps | Saving alerts and tracking their review status |
| Admin features: users, roles, unlock/disable, alert thresholds | Login screen and role-based views in the Streamlit dashboard |
| Input validation with Pydantic schemas and path/query limits | HTTPS/TLS and encryption at rest (deployment concerns, see Limitations) |
| Data minimization: no names in lists/exports, masked policy numbers | Rate limiting by IP address |

## 1. Authentication: who are you?

**Passwords are hashed with Argon2id** (`security/authentication.py`, library
`argon2-cffi`). A hash is one-way: we can check a password against it, but
nobody can turn the hash back into the password. Argon2id is OWASP's first
recommendation for password storage because it is deliberately slow and
memory-hungry, which makes guessing stolen hashes expensive. Every hash has its
own random salt, so two users with the same password get different hashes.

Why argon2-cffi? It is the reference Python binding for Argon2, its defaults
follow RFC 9106, and it is one small dependency. The standard library's
`hashlib.scrypt` would also be acceptable; bcrypt is older and limits passwords
to 72 bytes.

**No passwords or hashes are committed.** `data/sample_data/users.csv` has an
empty `password_hash` column. A hash of a password everyone can read in the
repo is as good as the password. For local use you choose a demo password in
`.env` (`HEALTHFLOW_DEMO_PASSWORD`, at least 12 characters); the API hashes it
when it starts and keeps the hashes in memory.

**Login failures all look the same.** Unknown username, wrong password, locked
and disabled accounts all return HTTP 401 "Invalid username or password." An
unknown username still costs one Argon2 check against a dummy hash, so the
response time does not reveal which usernames exist. The real reason is kept in
the audit log for investigators.

**Lockout.** Five wrong passwords in a row lock the account (`account_status =
locked`) until an administrator sets it back to active. A successful login
resets the counter.

**Sessions.** A successful login returns a random 256-bit token
(`secrets.token_urlsafe(32)`). The client sends it as `Authorization: Bearer
<token>`. The server stores only its SHA-256 digest, so a leaked session table
cannot be replayed. Sessions end after 30 minutes without use, at logout, or
when an administrator disables the user.

Why opaque tokens and not JWTs? A JWT is valid until it expires and cannot be
revoked without extra machinery; a server-side session can be ended instantly
(logout, disabled user) and needs no signing key or extra library. The cost is
that sessions live in the server's memory, so they are lost on restart.

## 2. Authorization: what may you do?

Role-based access control (`security/authorization.py`). Permissions belong to
roles; each user has one role. Unknown permissions and unknown roles are denied.

| Permission | What it allows | Employee | Supervisor | Admin |
|---|---|:-:|:-:|:-:|
| `accounts:view` | list accounts, open account detail | ✅ | ✅ | |
| `accounts:update` | move an account through the review workflow | ✅ | ✅ | |
| `dashboard:view` | departmental KPIs | | ✅ | |
| `reports:export` | operational reports: download accounts as CSV | | ✅ | |
| `activity:view` | employee account activity | | ✅ | |
| `audit:view` | full security audit log | | | ✅ |
| `alerts:view` | suspicious-activity alerts | | | ✅ |
| `users:manage` | list users, disable, unlock | | | ✅ |
| `roles:manage` | change a user's role | | | ✅ |
| `settings:manage` | alert thresholds | | | ✅ |

Design choices:

- **Least privilege.** Administrators run the system but do not get patient
  accounts. Supervisors see employee *account* activity, not the full security
  log.
- **Enforced on the backend.** Every protected route declares
  `Depends(require(PERMISSION))` (`backend/dependencies.py`), which runs before
  the route. A denied attempt is audit-logged and answered with HTTP 403.
  `tests/test_api.py` calls every route as every role, and fails if a new route
  is added without being added to that test.
- **Changes apply immediately.** The user is re-read on every request, so a
  role change or a disabled account takes effect on the next call.
- **Admins cannot change their own role or status**, which prevents locking the
  last administrator out by accident.

## 3. Audit logging

`security/audit_logging.py`. Each event has the fields the brief asks for:

| Field | Example |
|---|---|
| `log_id` | 42 |
| `timestamp` | 2026-12-01T09:00:12 |
| `user_id`, `username` | 1, employee1 (empty for unknown usernames) |
| `event_type` | `account_viewed` |
| `action` | `GET /accounts/HF-1001` |
| `account_id` | HF-1001, when relevant |
| `event_status` | `success`, `failure` or `denied` |
| `source` | client address |
| `details` | allow-listed keys only, e.g. `{"previous_status": "open", "new_status": "under_review"}` |

Event types: `login`, `login_failed`, `logout`, `user_locked`,
`account_list_viewed`, `account_viewed`, `account_updated`, `account_exported`,
`permission_denied`, `user_role_changed`, `user_status_changed`,
`settings_changed`.

Rules:

- **Append-only.** `AuditLog` has `record` and `events` and nothing else; events
  are frozen dataclasses. In PostgreSQL the plan is to grant the app INSERT and
  SELECT on `audit_logs`, but not UPDATE or DELETE.
- **No sensitive values.** Only identifiers are logged. Extra details pass an
  allow-list (`ALLOWED_DETAIL_KEYS`), so a patient name, birth date, policy
  number or password is dropped even if a caller passes it. Review notes are
  not logged (only `has_notes: true`); they are kept in the review history.
- **Unknown usernames are not logged.** Something typed into the username box
  that matches no user might be a password typed in the wrong box.
- **Bounded.** Text is cut to 200 characters.
- **Stored** in memory and appended to `logs/audit_log.jsonl` (ignored by git).

## 4. Suspicious-activity alerts

`security/anomaly_detection.py` reads the audit log and applies five rules.
Thresholds are defaults chosen for this demo and can be changed by an
administrator (`PUT /settings/detection`).

| Rule | Fires when | Severity |
|---|---|---|
| `EXCESSIVE_LOOKUPS` | one user opens 30+ accounts within 10 minutes | Medium |
| `REPEATED_FAILED_LOGINS` | 5+ failed logins within 15 minutes for one user, or for unknown usernames from one address | High |
| `RESTRICTED_ACCESS_ATTEMPTS` | 3+ permission-denied events for one user within 30 minutes | Medium |
| `LARGE_EXPORT` | one export of 100+ records (250+ is High) | Medium / High |
| `OUTSIDE_WORKING_HOURS` | a successful login or account activity outside the user's `work_start`-`work_end` (overnight shifts supported); one alert per user per day | Low |

The windowed rules use a **sliding window**: walk the user's events in time
order, keep those from the last N minutes, raise one alert when the count hits
the threshold, then start counting again. 60 rapid lookups give two alerts, not
thirty-one.

Every alert has a description, user, timestamp, severity, reason (the numbers
and the threshold), recommended investigation steps and the audit `log_id`s
behind it. **Alerts are indicators for human review, not proof of malicious
activity**: a burst of lookups may be a planned bulk review, a late login may
be approved overtime.

## 5. Input validation

- Request bodies are Pydantic models with `extra="forbid"` (unknown fields are
  rejected, so `{"role": "admin"}` cannot be slipped into a login), fixed value
  lists (`Literal`) and length limits (`backend/schemas/api.py`).
- Account IDs must match `^HF-\d{4,6}$`; `limit`, `offset` and filters have
  ranges or fixed lists. Bad input gets HTTP 422 before our code runs.
- Passwords longer than 128 characters are rejected without hashing them, so a
  huge "password" cannot tie up the server.
- SQL injection: the API does not build SQL today (it reads CSVs). When it
  moves to PostgreSQL, queries will go through SQLAlchemy with bound
  parameters, never string formatting.
- File uploads: the API has none.

## 6. Data minimization

- Account lists and CSV exports carry IDs, status, dates and risk, no names.
- Account detail shows name and birth date (needed to confirm the right
  person) and masks the policy number to its last four characters; phone and
  address are not returned.
- API responses never include password hashes; `User.__repr__` hides them too.

## Limitations

Written down on purpose. These are the gaps between this demo and a real system.

- **State is in memory.** Users' lockout state, sessions, status changes and
  review history reset when the API restarts. Only the audit log file
  survives. PostgreSQL storage is planned.
- **No HTTPS in local development.** `uvicorn` serves plain HTTP on localhost.
  A deployment would need TLS in front of the API (for example a reverse
  proxy), or tokens and passwords could be read on the network.
- **No encryption at rest.** The CSVs and the audit log file are plain text.
  Real deployments would rely on database/disk encryption and key management.
- **One shared demo password** for all sample users, set in `.env`. Fine for a
  local demo, never for real users.
- **The audit log file is not tamper-proof.** Anyone with file access can edit
  it. Real systems ship logs to separate, write-once storage.
- **Alert rules are simple.** They catch only the five patterns above, use
  fixed thresholds and run on request rather than continuously.
- **No rate limiting by IP.** Lockout stops guessing one account, but someone
  could try one password against many accounts. The unknown-username rule and
  per-user lockout reduce this, a proxy-level rate limit would close it.

## Security tests

`tests/test_security.py` (unit) and `tests/test_api.py` (through the API)
check, among other things:

- hashes are Argon2id, salted and never contain the password; bad hashes never crash verification
- unknown user and wrong password give identical responses; lockout after 5 failures; admin unlock
- tokens expire after 30 idle minutes, end at logout and when a user is disabled
- **every route × every role**: allowed roles get through, others get 403 and a `permission_denied` event
- the audit log has no edit/delete methods, drops non-allow-listed keys and never contains passwords or typed unknown usernames
- each alert rule fires at its threshold and not below; overnight shifts are handled
- malformed IDs, unexpected fields, wrong types, over-long input and out-of-range queries return 422
- the demo script produces exactly one alert per rule
