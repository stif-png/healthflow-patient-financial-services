"""Module C: the numbers behind the operations dashboard.

This file has NO Streamlit code. It turns Module A and Module B results into
two plain pandas tables, then computes every metric from those tables:

    accounts table  one row per account: status, dates, money, risk level
    issues table    one row per issue:   which account, rule, category, severity

Why split it this way? The Streamlit page (dashboard/app.py) only draws what
this file returns, so every number on screen can be tested with Pytest
without starting a browser (see tests/test_dashboard.py).

Definitions used on the dashboard (also in docs/dashboard_metrics.md):
- Processed: every account loaded and checked by Modules A and B.
- Reviewed: a person has picked the account up (status under_review,
  resolved or closed).
- Flagged: at least one Module A or Module B issue.
- Requires manual review: flagged and not yet resolved or closed.
- Cleared: no issues from either module.
- Resolved: status resolved or closed. Time to resolve = resolved_at minus
  created_at, in days.
"""
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from claims.claim_review import potential_consequence, review_claims
from data.generate_data import TODAY as GENERATOR_TODAY
from validation.engine import load_from_tables, validate_accounts
from validation.models import SEVERITY_ORDER, parse_amount

DEFAULT_DATA = Path(__file__).resolve().parent.parent / "data" / "sample_data"

RISK_LEVELS = ["Critical", "High", "Medium", "Low"]
NO_RISK = "No claim risk"
ACCOUNT_STATUSES = ["open", "pending_review", "under_review", "resolved", "closed"]
REVIEWED_STATUSES = {"under_review", "resolved", "closed"}
RESOLVED_STATUSES = {"resolved", "closed"}


@dataclass
class DashboardData:
    accounts: pd.DataFrame
    issues: pd.DataFrame
    as_of: date


# ---------------------------------------------------------------------------
# 1. Build the two tables.
# ---------------------------------------------------------------------------
def build_dashboard_data(df: pd.DataFrame, as_of: date = GENERATOR_TODAY) -> DashboardData:
    """Run Modules A and B once and shape their results for the dashboard."""
    module_a = validate_accounts(df)
    module_b = review_claims(df, as_of=as_of)

    # Issues table. Module B repeats Module A's issues for accounts it reviews,
    # so from Module B we only add the claim-only rules (authorization, filing
    # deadline, earlier denial). Each issue is counted once.
    rows = [{**i.to_dict(), "source": "Module A", "consequence": potential_consequence(i)}
            for i in module_a]
    module_a_keys = {(i.account_id, i.rule_id) for i in module_a}
    for r in module_b:
        for i in r.issues:
            if (i.account_id, i.rule_id) not in module_a_keys:
                rows.append({**i.to_dict(), "source": "Module B",
                             "consequence": potential_consequence(i)})
    issue_cols = ["account_id", "rule_id", "category", "severity", "field",
                  "explanation", "recommended_action", "status", "source", "consequence"]
    issues = pd.DataFrame(rows, columns=issue_cols)

    # Accounts table.
    acc = pd.DataFrame({
        "account_id": df["account_id"],
        "claim_id": df.get("claim_id", ""),
        "claim_status": df.get("claim_status", ""),
        "account_status": df["account_status"],
        "service_date": pd.to_datetime(df["service_date"], errors="coerce"),
        "created_at": pd.to_datetime(df["created_at"], errors="coerce"),
        "resolved_at": pd.to_datetime(df.get("resolved_at", ""), errors="coerce"),
        "exposure": [_amount(r) for r in df.to_dict(orient="records")],
    })
    acc["month"] = acc["service_date"].dt.to_period("M").dt.to_timestamp()
    acc["is_resolved"] = acc["account_status"].isin(RESOLVED_STATUSES)
    acc["is_reviewed"] = acc["account_status"].isin(REVIEWED_STATUSES)
    acc["days_to_resolve"] = (acc["resolved_at"] - acc["created_at"]).dt.days
    acc.loc[~acc["is_resolved"], "days_to_resolve"] = pd.NA

    flagged_ids = set(issues["account_id"])
    acc["is_flagged"] = acc["account_id"].isin(flagged_ids)
    acc["issue_count"] = acc["account_id"].map(issues["account_id"].value_counts()).fillna(0).astype(int)

    risk = {r.account_id: (r.risk_level, r.score.total, r.score.explain()) for r in module_b}
    acc["risk_level"] = acc["account_id"].map(lambda a: risk.get(a, (NO_RISK,))[0])
    acc["priority_score"] = acc["account_id"].map(lambda a: risk.get(a, (None, 0))[1])
    acc["score_breakdown"] = acc["account_id"].map(lambda a: risk.get(a, (None, 0, ""))[2])
    acc["needs_review"] = acc["is_flagged"] & ~acc["is_resolved"]

    # Which issue categories each account has, used by the "issue category" filter.
    cats = issues.groupby("account_id")["category"].agg(lambda s: sorted(set(s)))
    acc["categories"] = acc["account_id"].map(cats).apply(lambda v: v if isinstance(v, list) else [])
    return DashboardData(acc, issues, as_of)


def load_dashboard_data(folder=DEFAULT_DATA, as_of: date = GENERATOR_TODAY) -> DashboardData:
    return build_dashboard_data(load_from_tables(folder), as_of)


def _amount(record: dict) -> float:
    """Simulated money at stake: claim amount, else total charge, else 0."""
    for key in ("claim_amount", "total_charge"):
        value = parse_amount(record.get(key))
        if value is not None:
            return float(value)
    return 0.0


# ---------------------------------------------------------------------------
# 2. Filters (date, account status, issue category, risk level).
# ---------------------------------------------------------------------------
def apply_filters(data: DashboardData, start=None, end=None, statuses=None,
                  categories=None, risk_levels=None) -> DashboardData:
    """Return a smaller DashboardData. Empty or None means "don't filter on it".

    The category filter keeps accounts that have at least one issue in a chosen
    category, and keeps only those issues, so charts answer "how big is THIS
    kind of problem". Accounts with no issues drop out once a category is picked.
    """
    acc = data.accounts
    mask = pd.Series(True, index=acc.index)
    if start is not None:
        mask &= acc["service_date"] >= pd.Timestamp(start)
    if end is not None:
        mask &= acc["service_date"] <= pd.Timestamp(end)
    if statuses:
        mask &= acc["account_status"].isin(statuses)
    if risk_levels:
        mask &= acc["risk_level"].isin(risk_levels)
    if categories:
        mask &= acc["categories"].apply(lambda cs: bool(set(cs) & set(categories)))
    acc = acc[mask]

    issues = data.issues[data.issues["account_id"].isin(acc["account_id"])]
    if categories:
        issues = issues[issues["category"].isin(categories)]
    return DashboardData(acc, issues, data.as_of)


# ---------------------------------------------------------------------------
# 3. Metrics and chart tables.
# ---------------------------------------------------------------------------
def accounts_with_category(data: DashboardData, category: str) -> int:
    return data.issues.loc[data.issues["category"] == category, "account_id"].nunique()


def kpis(data: DashboardData) -> dict:
    """The ten headline numbers from the brief."""
    acc = data.accounts
    resolved_days = acc["days_to_resolve"].dropna()
    return {
        "processed": len(acc),
        "reviewed": int(acc["is_reviewed"].sum()),
        "missing_info": accounts_with_category(data, "Missing information"),
        "insurance": accounts_with_category(data, "Insurance"),
        "claim_risk": int((acc["risk_level"] != NO_RISK).sum()),
        "duplicates": accounts_with_category(data, "Duplicate record"),
        "needs_review": int(acc["needs_review"].sum()),
        "cleared": int((~acc["is_flagged"]).sum()),
        "resolved": int(acc["is_resolved"].sum()),
        "avg_days_to_resolve": round(float(resolved_days.mean()), 1) if len(resolved_days) else None,
    }


def processing_overview(data: DashboardData) -> pd.DataFrame:
    """Funnel-style counts: processed -> flagged -> needs review / resolved; cleared."""
    k = kpis(data)
    acc = data.accounts
    return pd.DataFrame({
        "stage": ["Processed", "Cleared (no issues)", "Flagged", "Flagged and resolved",
                  "Flagged, awaiting review"],
        "accounts": [k["processed"], k["cleared"], int(acc["is_flagged"].sum()),
                     int((acc["is_flagged"] & acc["is_resolved"]).sum()), k["needs_review"]],
    })


def issues_by_category(data: DashboardData) -> pd.DataFrame:
    """Data-quality issues (Module A) per category, most common first."""
    a = data.issues[data.issues["source"] == "Module A"]
    out = a.groupby("category").agg(issues=("rule_id", "size"),
                                    accounts=("account_id", "nunique")).reset_index()
    return out.sort_values(["issues", "category"], ascending=[False, True], ignore_index=True)


def issues_by_rule(data: DashboardData, open_only: bool = False) -> pd.DataFrame:
    """Every rule, with how many issues and accounts it touches.

    open_only=True counts only accounts that still need review: that is the
    department's current workload.
    """
    issues = data.issues
    if open_only:
        open_ids = data.accounts.loc[data.accounts["needs_review"], "account_id"]
        issues = issues[issues["account_id"].isin(open_ids)]
    out = issues.groupby(["rule_id", "category"]).agg(
        issues=("account_id", "size"), accounts=("account_id", "nunique")).reset_index()
    return out.sort_values(["issues", "rule_id"], ascending=[False, True], ignore_index=True)


def risk_distribution(data: DashboardData) -> pd.DataFrame:
    """Accounts per Module B risk level, always in Critical -> Low order."""
    counts = data.accounts["risk_level"].value_counts()
    return pd.DataFrame({"risk_level": RISK_LEVELS,
                         "accounts": [int(counts.get(l, 0)) for l in RISK_LEVELS]})


def status_breakdown(data: DashboardData) -> pd.DataFrame:
    counts = data.accounts["account_status"].value_counts()
    return pd.DataFrame({"account_status": ACCOUNT_STATUSES,
                         "accounts": [int(counts.get(s, 0)) for s in ACCOUNT_STATUSES]})


def monthly_trend(data: DashboardData, complete_only: bool = True) -> pd.DataFrame:
    """Per service month: accounts, flagged accounts, flagged share, still unresolved.

    complete_only drops the month that contains as_of (and anything later):
    a month with only a day or two of data would make the trend jump.
    """
    acc = data.accounts.dropna(subset=["month"])
    if complete_only:
        acc = acc[acc["month"] < pd.Timestamp(data.as_of).to_period("M").to_timestamp()]
    g = acc.groupby("month").agg(accounts=("account_id", "size"),
                                 flagged=("is_flagged", "sum"),
                                 awaiting_review=("needs_review", "sum")).reset_index()
    g["flagged_share"] = (g["flagged"] / g["accounts"]).round(3)
    return g


def resolution_time_by_month(data: DashboardData) -> pd.DataFrame:
    """Average days to resolve, grouped by the month the account was resolved."""
    acc = data.accounts.dropna(subset=["resolved_at", "days_to_resolve"])
    acc = acc.assign(resolved_month=acc["resolved_at"].dt.to_period("M").dt.to_timestamp())
    out = acc.groupby("resolved_month").agg(avg_days=("days_to_resolve", "mean"),
                                            resolved=("account_id", "size")).reset_index()
    out["avg_days"] = out["avg_days"].astype(float).round(1)
    return out


def exposure_by_risk(data: DashboardData) -> pd.DataFrame:
    """Simulated dollars on flagged, unpaid claims, by risk level."""
    acc = data.accounts
    return pd.DataFrame({
        "risk_level": RISK_LEVELS,
        "exposure": [round(float(acc.loc[acc["risk_level"] == l, "exposure"].sum()), 2)
                     for l in RISK_LEVELS],
        "accounts": [int((acc["risk_level"] == l).sum()) for l in RISK_LEVELS],
    })


def review_queue(data: DashboardData, limit: int | None = 25) -> pd.DataFrame:
    """Accounts awaiting review, highest Module B priority first."""
    acc = data.accounts[data.accounts["needs_review"]].copy()
    acc["risk_rank"] = acc["risk_level"].map(lambda l: SEVERITY_ORDER.get(l, 9))
    top_issue = (data.issues.assign(rank=data.issues["severity"].map(SEVERITY_ORDER))
                 .sort_values(["rank", "rule_id"]).drop_duplicates("account_id")
                 .set_index("account_id"))
    acc["top_issue"] = acc["account_id"].map(top_issue["rule_id"])
    acc["recommended_action"] = acc["account_id"].map(top_issue["recommended_action"])
    acc = acc.sort_values(["priority_score", "risk_rank", "account_id"],
                          ascending=[False, True, True])
    cols = ["account_id", "risk_level", "priority_score", "score_breakdown", "issue_count",
            "top_issue", "recommended_action", "account_status", "claim_status", "exposure"]
    out = acc[cols].reset_index(drop=True)
    return out if limit is None else out.head(limit)


def insights(data: DashboardData) -> list[str]:
    """Plain-English answers to the brief's operational questions."""
    out = []
    k = kpis(data)
    if k["processed"] == 0:
        return ["No accounts match the current filters."]

    missing = data.issues[data.issues["category"] == "Missing information"]
    if len(missing):
        top = missing["rule_id"].value_counts()
        out.append(f"Most common cause of incomplete records: {top.index[0]} "
                   f"({int(top.iloc[0])} issues).")
    workload = issues_by_rule(data, open_only=True)
    if len(workload):
        w = workload.iloc[0]
        out.append(f"Largest open workload: {w['rule_id']} on {int(w['accounts'])} accounts "
                   "still awaiting review.")
    out.append(f"{k['needs_review']} flagged accounts are awaiting review "
               f"({k['needs_review'] / k['processed']:.0%} of accounts shown).")

    trend = monthly_trend(data)
    if len(trend) >= 4:
        recent, before = trend.tail(3), trend.iloc[-6:-3]
        r, b = recent["flagged_share"].mean(), before["flagged_share"].mean()
        direction = "lower" if r < b else "higher" if r > b else "the same as"
        out.append(f"Flagged share over the last 3 service months is {r:.0%}, "
                   f"{direction} than the 3 months before ({b:.0%}).")

    exp = exposure_by_risk(data)
    crit = exp[exp["risk_level"].isin(["Critical", "High"])]
    if crit["accounts"].sum():
        out.append(f"Prioritize Critical and High risk claims: {int(crit['accounts'].sum())} "
                   f"accounts with ${crit['exposure'].sum():,.0f} in simulated charges.")
    return out
