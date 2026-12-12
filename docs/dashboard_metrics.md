# Dashboard metric definitions (Module C)

Every number on the dashboard is computed in `dashboard/metrics.py` from the results of Module A (record validation) and Module B (claim-denial risk). All data is synthetic.

| Metric | Definition |
|---|---|
| Accounts processed | Every account loaded and checked by Modules A and B. |
| Accounts reviewed | A person has picked the account up: status `under_review`, `resolved` or `closed`. |
| Missing information | Accounts with at least one Module A issue in the *Missing information* category. |
| Insurance issues | Accounts with at least one Module A issue in the *Insurance* category. |
| Potential claim-denial risks | Accounts Module B gave a risk level (Critical, High, Medium or Low). Paid claims are skipped. |
| Duplicate records | Accounts flagged as a possible duplicate patient or duplicate account. |
| Require manual review | Flagged by Module A or B, and status is not `resolved` or `closed`. |
| Cleared | No issue from either module. |
| Resolved or closed | Status `resolved` or `closed`. |
| Avg days to resolve | Mean of `resolved_at - created_at` in days, for resolved or closed accounts. |

Each issue is counted once. Module B repeats Module A's issues for the claims it reviews, so the dashboard only adds Module B's claim-only rules (authorization, filing deadline, earlier denial) on top of Module A.

## Filters

- **Service date**: keeps accounts whose service date is in the range.
- **Account status** and **Risk level**: keep matching accounts. "No claim risk" means Module B did not flag the account.
- **Issue category**: keeps accounts with at least one issue in a chosen category, and only counts those issues in the charts. Accounts with no issues drop out once a category is chosen.

## Trends

Trend charts group accounts by service month and leave out the month that contains the as-of date (2026-12-01 for the sample data), because a month with one day of data would make the line jump.

## Limits of the synthetic data

- The generator picks account statuses at random, independent of whether an account has issues. In a real department, flagged accounts would move through review differently from clean ones, so status counts here show how the dashboard works, not real workflow patterns.
- `resolved_at` is a simulated 1 to 45 days after `created_at`.
- Exposure is the claim amount (or total charge) in fictional dollars, not an estimate of money actually lost.
