-- Load the generated CSVs into the HealthFlow database.
-- Run from the repository root, after schema.sql:
--   python data/generate_data.py
--   psql -d healthflow -f database/schema.sql
--   psql -d healthflow -f database/load_sample_data.sql
-- Empty CSV cells become NULL, which is how missing data is represented.

\copy patients (patient_id, first_name, last_name, date_of_birth, phone, address) FROM 'data/sample_data/patients.csv' CSV HEADER NULL ''
\copy patient_accounts (account_id, patient_id, service_date, billing_code, service_description, requires_authorization, account_status, total_charge, outstanding_balance, created_at, resolved_at) FROM 'data/sample_data/accounts.csv' CSV HEADER NULL ''
\copy insurance FROM 'data/sample_data/insurance.csv' CSV HEADER NULL ''
\copy claims FROM 'data/sample_data/claims.csv' CSV HEADER NULL ''
\copy users (user_id, username, password_hash, role, account_status, work_start, work_end) FROM 'data/sample_data/users.csv' CSV HEADER NULL ''

-- users.user_id is SERIAL; we inserted explicit ids, so move the counter past them.
SELECT setval('users_user_id_seq', (SELECT max(user_id) FROM users));
