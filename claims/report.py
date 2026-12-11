"""Print the claim-denial risk report (Module B).

Run from the project root:
    python -m claims.report                         # data/sample_data/
    python -m claims.report --as-of 2027-01-15      # pretend it is another day
    python -m claims.report --limit 0 --csv reports/claim_risk.csv
"""
import argparse
import csv
from collections import Counter
from datetime import date
from pathlib import Path

from data.generate_data import TODAY as GENERATOR_TODAY
from validation.engine import load_accounts, load_from_tables
from validation.models import SEVERITY_ORDER

from .claim_review import potential_consequence, review_claims
from .risk_scoring import FILING_WINDOW_DAYS

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data" / "sample_data"
# Filing deadlines depend on "today". The generator builds its data around a
# fixed today, so the report uses the same date unless told otherwise. With the
# real date, the committed sample data would drift further past every deadline
# each month and the report would change over time.
DEFAULT_AS_OF = GENERATOR_TODAY


def build_report(df, results, as_of: date, limit=None) -> str:
    reviewed = int((df["claim_status"] != "paid").sum()) if "claim_status" in df else len(df)
    lines = ["=" * 70,
             "HealthFlow - Pre-Submission Claim Risk Report",
             "Synthetic data only. Flags are POTENTIAL problems for human review.",
             "They do not guarantee approval or determine actual coverage.",
             "=" * 70,
             f"As of:                     {as_of}  (simulated {FILING_WINDOW_DAYS}-day filing window)",
             f"Claims reviewed (not paid): {reviewed}",
             f"Accounts at risk:          {len(results)}",
             "\nAccounts by risk level:"]
    by_level = Counter(r.risk_level for r in results)
    for level in sorted(by_level, key=SEVERITY_ORDER.get):
        lines.append(f"  {level:<9} {by_level[level]:>4}")

    lines.append("\nMost common issues:")
    for rule_id, n in Counter(i.rule_id for r in results for i in r.issues).most_common():
        lines.append(f"  {rule_id:<30} {n:>4}")

    shown = results if limit is None else results[:limit]
    lines.append(f"\nReview queue ({len(shown)} of {len(results)}, highest priority first):")
    for r in shown:
        lines.append("-" * 70)
        lines.append(f"Account ID: {r.account_id}   Claim: {r.claim_id or 'n/a'} "
                     f"({r.claim_status or 'unknown'})")
        lines.append(f"Risk level: {r.risk_level}   Priority score: {r.score.explain()}")
        for issue in r.issues:
            lines.append(f"  Potential issue: {issue.explanation}")
            lines.append(f"    Rule: {issue.rule_id}   Risk level: {issue.severity}")
            lines.append(f"    Potential consequence: {potential_consequence(issue)}")
            lines.append(f"    Recommended action: {issue.recommended_action}")
        lines.append("  Status: Pending review")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="HealthFlow claim-denial risk report")
    parser.add_argument("path", nargs="?", default=DEFAULT_DATA, type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, default=DEFAULT_AS_OF,
                        help=f"date used for filing deadlines (YYYY-MM-DD, default {DEFAULT_AS_OF}, "
                             "the date the synthetic data is built around)")
    parser.add_argument("--limit", type=int, default=10,
                        help="how many accounts to detail (0 = all)")
    parser.add_argument("--csv", type=Path, help="also write one row per issue to this CSV")
    args = parser.parse_args()

    df = load_from_tables(args.path) if args.path.is_dir() else load_accounts(args.path)
    results = review_claims(df, as_of=args.as_of)
    print(build_report(df, results, args.as_of, limit=args.limit or None))

    if args.csv:
        rows = [row for r in results for row in r.to_rows()]
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with open(args.csv, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["account_id"])
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nSaved {len(rows)} issue rows to {args.csv}")


if __name__ == "__main__":
    main()
