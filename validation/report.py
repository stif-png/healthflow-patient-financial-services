"""Print a readable validation report for a CSV of synthetic accounts.

Run from the project root:
    python -m validation.report                          # data/sample_data/ (generator output)
    python -m validation.report path/to/sample_data/ --limit 5
    python -m validation.report --csv reports/issues.csv # also save every issue
    python -m validation.report path/to/flat_accounts.csv  # one pre-joined CSV also works
"""
import argparse
import csv
from collections import Counter
from pathlib import Path

from .engine import load_accounts, load_from_tables, validate_accounts
from .models import SEVERITY_ORDER

# Folder written by data/generate_data.py (patients, accounts, insurance, claims CSVs).
DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data" / "sample_data"


def build_report(df, issues, limit=None) -> str:
    lines = []
    flagged = {i.account_id for i in issues}
    total = len(df)

    lines.append("=" * 70)
    lines.append("HealthFlow - Patient Financial Record Validation Report")
    lines.append("Synthetic data only. Flags are prompts for human review, not decisions.")
    lines.append("=" * 70)
    lines.append(f"Accounts checked:        {total}")
    lines.append(f"Accounts needing review: {len(flagged)} ({len(flagged) / total:.0%})")
    lines.append(f"Accounts cleared:        {total - len(flagged)}")
    lines.append(f"Total issues found:      {len(issues)}")

    lines.append("\nIssues by severity:")
    by_sev = Counter(i.severity for i in issues)
    for sev in sorted(by_sev, key=SEVERITY_ORDER.get):
        lines.append(f"  {sev:<9} {by_sev[sev]:>4}")

    lines.append("\nMost common issues:")
    for rule_id, n in Counter(i.rule_id for i in issues).most_common():
        lines.append(f"  {rule_id:<30} {n:>4}")

    # Group issues per account, worst account first.
    per_account: dict[str, list] = {}
    for issue in issues:
        per_account.setdefault(issue.account_id, []).append(issue)
    ranked = sorted(per_account.items(),
                    key=lambda kv: (min(SEVERITY_ORDER[i.severity] for i in kv[1]),
                                    -len(kv[1]), kv[0]))
    shown = ranked if limit is None else ranked[:limit]

    lines.append(f"\nAccount details ({len(shown)} of {len(ranked)} flagged accounts):")
    for account_id, account_issues in shown:
        lines.append("-" * 70)
        lines.append(f"Account ID: {account_id}")
        for issue in account_issues:
            lines.append(f"  Issue: {issue.rule_id} ({issue.category}, field: {issue.field})")
            lines.append(f"    Severity: {issue.severity}")
            lines.append(f"    Why: {issue.explanation}")
            lines.append(f"    Recommended action: {issue.recommended_action}")
            lines.append(f"    Status: {issue.status}")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="HealthFlow record validation report")
    parser.add_argument("path", nargs="?", default=DEFAULT_DATA, type=Path)
    parser.add_argument("--limit", type=int, default=10,
                        help="how many flagged accounts to detail (0 = all)")
    parser.add_argument("--csv", type=Path, help="also write every issue to this CSV")
    args = parser.parse_args()

    df = load_from_tables(args.path) if args.path.is_dir() else load_accounts(args.path)
    issues = validate_accounts(df)
    print(build_report(df, issues, limit=args.limit or None))

    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with open(args.csv, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(issues[0].to_dict()) if issues else ["account_id"])
            writer.writeheader()
            writer.writerows(i.to_dict() for i in issues)
        print(f"\nSaved {len(issues)} issues to {args.csv}")


if __name__ == "__main__":
    main()
