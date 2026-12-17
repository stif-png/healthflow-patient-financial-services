-- HealthFlow PostgreSQL schema (draft v0.1)
-- All data stored here is synthetic. This schema is a learning/portfolio design,
-- not a certified or compliance-reviewed healthcare system.
--
-- Load with:  psql -d healthflow -f database/schema.sql
-- Safe to re-run: it drops and recreates every table.

BEGIN;

DROP TABLE IF EXISTS account_review_history, audit_logs, validation_issues,
                     claims, insurance, patient_accounts, users, patients CASCADE;

-- ---------------------------------------------------------------------------
-- Patients: one row per (fictional) person.
-- ---------------------------------------------------------------------------
CREATE TABLE patients (
    patient_id      VARCHAR(20)  PRIMARY KEY,           -- e.g. P-10001
    first_name      VARCHAR(100) NOT NULL,
    last_name       VARCHAR(100) NOT NULL,
    date_of_birth   DATE,                               -- nullable: missing DOB is a planted error
    phone           VARCHAR(20),
    address         VARCHAR(255),
    created_at      TIMESTAMP    NOT NULL DEFAULT now()
);
-- Duplicate detection looks people up by name + birth date.
CREATE INDEX idx_patients_name_dob ON patients (lower(last_name), lower(first_name), date_of_birth);

-- ---------------------------------------------------------------------------
-- Users: HealthFlow staff who log in (employee / supervisor / admin).
-- ---------------------------------------------------------------------------
CREATE TABLE users (
    user_id         SERIAL       PRIMARY KEY,
    username        VARCHAR(50)  NOT NULL UNIQUE,
    password_hash   VARCHAR(255),                       -- set by the auth module, never plain text
    role            VARCHAR(20)  NOT NULL CHECK (role IN ('employee', 'supervisor', 'admin')),
    account_status  VARCHAR(20)  NOT NULL DEFAULT 'active'
                    CHECK (account_status IN ('active', 'disabled', 'locked')),
    work_start      TIME         NOT NULL DEFAULT '07:00',   -- configured working hours, used by
    work_end        TIME         NOT NULL DEFAULT '19:00',   -- the outside-hours alert (Module D)
    created_at      TIMESTAMP    NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Patient accounts: one row per visit / billable encounter.
-- ---------------------------------------------------------------------------
CREATE TABLE patient_accounts (
    account_id              VARCHAR(20)   PRIMARY KEY,  -- e.g. HF-1001
    patient_id              VARCHAR(20)   NOT NULL REFERENCES patients (patient_id),
    service_date            DATE          NOT NULL,
    billing_code            VARCHAR(20),                -- nullable: incomplete billing is a planted error
    service_description     VARCHAR(100),
    requires_authorization  BOOLEAN       NOT NULL DEFAULT FALSE,
    account_status          VARCHAR(20)   NOT NULL DEFAULT 'open'
                            CHECK (account_status IN ('open', 'pending_review', 'under_review',
                                                      'resolved', 'closed')),
    total_charge            NUMERIC(12,2) CHECK (total_charge >= 0),
    outstanding_balance     NUMERIC(12,2) CHECK (outstanding_balance >= 0),
    created_at              TIMESTAMP     NOT NULL DEFAULT now(),
    resolved_at             TIMESTAMP,                  -- set when status becomes resolved/closed
    CHECK (resolved_at IS NULL OR resolved_at >= created_at)
);
CREATE INDEX idx_accounts_patient      ON patient_accounts (patient_id);
CREATE INDEX idx_accounts_service_date ON patient_accounts (service_date);
CREATE INDEX idx_accounts_status       ON patient_accounts (account_status);

-- ---------------------------------------------------------------------------
-- Insurance: coverage on file for a patient.
-- Provider/policy/subscriber are nullable on purpose so the app can STORE the
-- bad data and then FLAG it; rejecting it at insert time would hide the problem.
-- ---------------------------------------------------------------------------
CREATE TABLE insurance (
    insurance_id    VARCHAR(20)  PRIMARY KEY,           -- e.g. INS-20001
    patient_id      VARCHAR(20)  NOT NULL REFERENCES patients (patient_id),
    provider_name   VARCHAR(100),
    policy_number   VARCHAR(30),
    subscriber_id   VARCHAR(30),
    coverage_start  DATE,
    coverage_end    DATE,
    CONSTRAINT chk_coverage_order CHECK (coverage_end IS NULL OR coverage_start IS NULL
                                         OR coverage_end >= coverage_start)
);
CREATE INDEX idx_insurance_patient ON insurance (patient_id);
CREATE INDEX idx_insurance_policy  ON insurance (policy_number);

-- ---------------------------------------------------------------------------
-- Claims: the bill sent (or to be sent) to the insurer for an account.
-- ---------------------------------------------------------------------------
CREATE TABLE claims (
    claim_id              VARCHAR(20)   PRIMARY KEY,    -- e.g. CLM-30001
    account_id            VARCHAR(20)   NOT NULL REFERENCES patient_accounts (account_id),
    submission_date       DATE,                         -- NULL until submitted
    claim_status          VARCHAR(20)   NOT NULL
                          CHECK (claim_status IN ('not_submitted', 'submitted', 'pending',
                                                  'paid', 'denied')),
    authorization_status  VARCHAR(20)   NOT NULL
                          CHECK (authorization_status IN ('not_required', 'approved',
                                                          'pending', 'missing')),
    claim_amount          NUMERIC(12,2) CHECK (claim_amount >= 0),
    denial_reason         VARCHAR(255)
);
CREATE INDEX idx_claims_account ON claims (account_id);
CREATE INDEX idx_claims_status  ON claims (claim_status);

-- ---------------------------------------------------------------------------
-- Validation issues: what Module A / Module B found.
-- ---------------------------------------------------------------------------
CREATE TABLE validation_issues (
    issue_id            SERIAL       PRIMARY KEY,
    account_id          VARCHAR(20)  NOT NULL REFERENCES patient_accounts (account_id),
    issue_category      VARCHAR(50)  NOT NULL,          -- e.g. missing_insurance, expired_coverage
    issue_description   TEXT         NOT NULL,          -- the plain-English "why it was flagged"
    severity            VARCHAR(10)  NOT NULL
                        CHECK (severity IN ('Critical', 'High', 'Medium', 'Low')),
    detection_timestamp TIMESTAMP    NOT NULL DEFAULT now(),
    resolution_status   VARCHAR(20)  NOT NULL DEFAULT 'open'
                        CHECK (resolution_status IN ('open', 'under_review', 'resolved', 'dismissed'))
);
CREATE INDEX idx_issues_account  ON validation_issues (account_id);
CREATE INDEX idx_issues_open     ON validation_issues (severity) WHERE resolution_status = 'open';

-- ---------------------------------------------------------------------------
-- Audit logs: who did what, when. Rows are only ever inserted, never edited.
-- ---------------------------------------------------------------------------
CREATE TABLE audit_logs (
    log_id          BIGSERIAL    PRIMARY KEY,
    user_id         INTEGER      REFERENCES users (user_id),    -- NULL for failed logins by unknown users
    event_type      VARCHAR(50)  NOT NULL,                      -- e.g. login, account_viewed, account_updated
    timestamp       TIMESTAMP    NOT NULL DEFAULT now(),
    account_id      VARCHAR(20)  REFERENCES patient_accounts (account_id),
    event_status    VARCHAR(20)  NOT NULL CHECK (event_status IN ('success', 'failure', 'denied')),
    action          VARCHAR(200),                              -- e.g. PATCH /accounts/HF-1001/status
    source          VARCHAR(200),                              -- client address
    event_details   TEXT                                       -- allow-listed details as JSON, no patient values
);
CREATE INDEX idx_audit_user_time ON audit_logs (user_id, timestamp);
CREATE INDEX idx_audit_account   ON audit_logs (account_id);

-- ---------------------------------------------------------------------------
-- Account review history: each status change a reviewer makes.
-- ---------------------------------------------------------------------------
CREATE TABLE account_review_history (
    review_id         SERIAL       PRIMARY KEY,
    account_id        VARCHAR(20)  NOT NULL REFERENCES patient_accounts (account_id),
    reviewer_id       INTEGER      NOT NULL REFERENCES users (user_id),
    previous_status   VARCHAR(20)  NOT NULL,
    updated_status    VARCHAR(20)  NOT NULL,
    resolution_notes  TEXT,
    timestamp         TIMESTAMP    NOT NULL DEFAULT now()
);
CREATE INDEX idx_review_account ON account_review_history (account_id, timestamp);

COMMIT;
