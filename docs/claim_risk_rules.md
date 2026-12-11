# Claim-denial risk rules (Module B)

Module B simulates a **pre-submission claim review**: before a claim goes to
the payer, find what could get it denied, say how serious that is, and rank the
accounts so the most urgent ones are worked first.

Everything here is a **documented rule**, not a prediction model. A reviewer
can explain any flag or score by reading this page.

> HealthFlow flags *potential* problems in synthetic data. It does not decide
> coverage, guarantee that a claim will be paid, or replace a billing
> professional's judgment. The filing window and other numbers below are
> simulated values chosen for this project, not real payer rules.

## How a review runs

1. **Reuse Module A.** `validation.engine.validate_accounts` already finds
   missing billing fields, expired coverage, invalid or incomplete insurance,
   service/coverage date conflicts and duplicate candidates
   ([validation_rules.md](validation_rules.md)). Module B keeps those issues and
   their severities instead of checking the same things twice.
2. **Add claim-only checks** (table below).
3. **Skip paid claims.** The payer already paid, so there is no denial left to
   prevent. Their data problems still appear in Module A's report.
4. **Classify and score** each remaining account that has at least one issue.

Code: `claims/claim_review.py` (checks and review), `claims/risk_scoring.py`
(risk level and score), `claims/report.py` (printed report and CSV export).

## Claim-only rules

| Rule ID | Risk level | Fires when | Potential consequence |
|---|---|---|---|
| FILING_DEADLINE_PASSED | **Critical** | Claim not submitted and today is past service date + 90 days | Payer may refuse the claim as late; balance may become uncollectable |
| MISSING_AUTHORIZATION | High | Service requires prior authorization and status is `missing`, blank, or `not_required` | Insurance claim denial or delayed reimbursement |
| AUTHORIZATION_PENDING | Medium | Service requires prior authorization and the request is still `pending` | Denial if sent before approval |
| FILING_DEADLINE_SOON | Medium | Claim not submitted and 0 to 14 days are left (due today still counts as on time) | Claim may be refused as late |
| PRIOR_DENIAL | Low | The claim was already denied (the reason is quoted) | Repeat denial if the cause is not fixed |

Module A issues get a consequence based on their rule or category, for example
"Denial for no active coverage on the date of service" for `COVERAGE_EXPIRED`
and "Claim rejected as incomplete" for missing information.

## Risk level of an account

The account takes the level of its **worst** issue:
Critical > High > Medium > Low. The brief's meanings:

- **Critical**: significant issue requiring immediate attention.
- **High**: likely to cause a processing problem.
- **Medium**: incomplete or inconsistent information requiring review.
- **Low**: minor discrepancy or informational warning.

## Priority score (0 to 100)

Four factors from the brief, each capped so none can drown out the others.

| Factor | Points |
|---|---|
| Severity of the worst issue | Critical 40, High 30, Medium 15, Low 5 |
| Number of failures | +5 for each issue after the first, up to 15 |
| Deadline proximity (unsent claims only) | Past due 25, 0 to 14 days left 20, 15 to 30 days left 10, otherwise 0 |
| Financial exposure (claim amount, else total charge) | $5,000+ 20, $1,000+ 12, $250+ 6, otherwise 0 |

The queue is sorted by score (highest first), then account ID. The report
prints the breakdown next to every score.

**Worked example** (also a test in `tests/test_claims.py`): an unsent $6,200
claim with 5 days left to file, a High issue and a Medium issue scores
`severity 30 + extra issues 5 + deadline 20 + exposure 20 = 75`.

## Design decisions

- **Deadlines need a fixed "today".** The sample data is built around
  2026-12-01 (`TODAY` in `data/generate_data.py`), and the report uses that date
  by default so its output doesn't change from month to month. Pass
  `--as-of YYYY-MM-DD` to use another date.
- **Only unsent claims race the filing deadline.** Once a claim is submitted,
  the clock that matters is the payer's response, which this simulation does
  not model.
- **Unsent claims are recent visits.** The generator places `not_submitted`
  claims 0 to 99 days before its `TODAY` (a computed shift, not a random draw,
  so other records are unchanged). Before this, unsent claims were spread over
  the whole year and most looked months overdue, which isn't realistic.
- **Severity and score are separate on purpose.** The level answers "how bad is
  the problem?"; the score answers "what should I work on first?". A Medium
  issue on a large claim due in 3 days can outrank a High issue with months to go.
- **Tested against the answer key.** Every planted `missing_authorization` on
  an unpaid claim is caught with the right rule, and no other account gets an
  authorization flag.

## Planned, not implemented yet

- **Missing documentation indicators.** The dataset has no documentation field
  yet (for example "medical records attached"). Adding one means a schema
  column, a generator change and a new rule.
- **Duplicate claims as their own check.** Today duplicates come from Module A's
  account-level duplicate rules, which also cover the claim because each
  account has one claim. A separate check is needed once an account can have
  several claims.
- **Payer-specific filing windows** instead of one simulated 90-day window.
