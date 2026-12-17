"""HealthFlow operations dashboard (Module C).

Run from the project root:
    streamlit run dashboard/app.py

This page only DRAWS. Every number comes from dashboard/metrics.py, which is
plain pandas and covered by tests/test_dashboard.py. Charts use Altair, which
ships with Streamlit, so nothing extra is installed.
"""
import sys
from pathlib import Path

# `streamlit run dashboard/app.py` puts dashboard/ on the import path, not the
# project root, so add the root to import validation/, claims/ and data/.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import altair as alt  # noqa: E402
import streamlit as st  # noqa: E402

from dashboard import metrics as m  # noqa: E402

BLUE = "#257de0"
RISK_COLORS = {"Critical": "#dc3c3d", "High": "#f18a59", "Medium": "#fbb315", "Low": "#9c9c9c"}

st.set_page_config(page_title="HealthFlow Operations Dashboard", layout="wide")


@st.cache_data
def load():
    # Modules A and B run once; Streamlit reuses the result on every click.
    return m.load_dashboard_data()


def bar(df, x, y, title, horizontal=False, color=None, fmt=",.0f"):
    """One bar chart in the dashboard's style: thin bars, rounded ends, tooltip."""
    enc_val = alt.X(f"{x}:Q", title=None, axis=alt.Axis(format=fmt)) if horizontal \
        else alt.Y(f"{y}:Q", title=None, axis=alt.Axis(format=fmt))
    enc_cat = alt.Y(f"{y}:N", sort=None, title=None, axis=alt.Axis(labelLimit=220)) if horizontal \
        else alt.X(f"{x}:N", sort=None, title=None, axis=alt.Axis(labelAngle=0))
    value_col = x if horizontal else y
    cat_col = y if horizontal else x
    chart = alt.Chart(df, title=title).mark_bar(
        cornerRadiusEnd=4, size=22 if horizontal else 36, color=BLUE)
    enc = {"x": enc_val, "y": enc_cat} if horizontal else {"x": enc_cat, "y": enc_val}
    if color:
        enc["color"] = alt.Color(f"{cat_col}:N", legend=None,
                                 scale=alt.Scale(domain=list(color), range=list(color.values())))
    tooltip = [alt.Tooltip(f"{c}:{'Q' if c == value_col else 'N'}",
                           format=fmt if c == value_col else "") for c in df.columns
               if c in (cat_col, value_col)]
    tooltip += [alt.Tooltip(f"{c}:Q", format=",") for c in df.columns
                if c not in (cat_col, value_col) and str(df[c].dtype) != "object"]
    return chart.encode(**enc, tooltip=tooltip).properties(height=260)


def line(df, x, y, title, fmt=",.0f", y_title=None):
    base = alt.Chart(df, title=title).encode(
        x=alt.X(f"{x}:T", title=None, axis=alt.Axis(format="%b")),
        y=alt.Y(f"{y}:Q", title=y_title, axis=alt.Axis(format=fmt), scale=alt.Scale(zero=True)),
        tooltip=[alt.Tooltip(f"{x}:T", format="%B %Y", title="month")]
        + [alt.Tooltip(f"{c}:Q", format=fmt if c == y else ",") for c in df.columns if c != x],
    )
    return (base.mark_line(strokeWidth=2, color=BLUE)
            + base.mark_point(size=60, filled=True, color=BLUE)).properties(height=260)


# ---------------------------------------------------------------------------
data = load()

st.title("HealthFlow Operations Dashboard")
st.caption(
    "Synthetic data only: every account, name and dollar amount is fictional. "
    "Flags are prompts for human review, not coverage decisions. "
    f"Filing deadlines are measured as of {data.as_of}, the date the sample data is built around."
)

# ---- Filters --------------------------------------------------------------
with st.sidebar:
    st.header("Filters")
    dates = data.accounts["service_date"].dropna()
    date_range = st.date_input("Service date", value=(dates.min().date(), dates.max().date()),
                               min_value=dates.min().date(), max_value=dates.max().date())
    statuses = st.multiselect("Account status", m.ACCOUNT_STATUSES)
    categories = st.multiselect("Issue category", sorted(data.issues["category"].unique()))
    risk_levels = st.multiselect("Risk level", m.RISK_LEVELS + [m.NO_RISK])
    st.caption("Leave a filter empty to include everything.")

start, end = (date_range + (None,))[:2] if isinstance(date_range, tuple) else (date_range, None)
view = m.apply_filters(data, start=start, end=end, statuses=statuses,
                       categories=categories, risk_levels=risk_levels)
k = m.kpis(view)

# ---- KPI tiles ------------------------------------------------------------
row1 = st.columns(5)
row1[0].metric("Accounts processed", f"{k['processed']:,}")
row1[1].metric("Accounts reviewed", f"{k['reviewed']:,}", help="Status under review, resolved or closed.")
row1[2].metric("Missing information", f"{k['missing_info']:,}")
row1[3].metric("Insurance issues", f"{k['insurance']:,}")
row1[4].metric("Potential claim-denial risks", f"{k['claim_risk']:,}")
row2 = st.columns(5)
row2[0].metric("Duplicate records", f"{k['duplicates']:,}")
row2[1].metric("Require manual review", f"{k['needs_review']:,}",
               help="Flagged by Module A or B and not resolved or closed yet.")
row2[2].metric("Cleared (no issues)", f"{k['cleared']:,}")
row2[3].metric("Resolved or closed", f"{k['resolved']:,}")
avg = k["avg_days_to_resolve"]
row2[4].metric("Avg days to resolve", "n/a" if avg is None else f"{avg}")

# ---- Insights -------------------------------------------------------------
st.subheader("What needs attention")
st.markdown("\n".join(f"- {line_}" for line_ in m.insights(view)))

# ---- Charts ---------------------------------------------------------------
c1, c2 = st.columns(2)
c1.altair_chart(bar(m.processing_overview(view), "accounts", "stage",
                    "1. Account processing overview", horizontal=True), width="stretch")
c2.altair_chart(bar(m.issues_by_category(view), "issues", "category",
                    "2. Data-quality issues by category (Module A)", horizontal=True),
                width="stretch")

c3, c4 = st.columns(2)
c3.altair_chart(bar(m.risk_distribution(view), "risk_level", "accounts",
                    "3. Potential claim-denial risk (Module B)", color=RISK_COLORS),
                width="stretch")
c4.altair_chart(bar(m.status_breakdown(view), "account_status", "accounts",
                    "4. Account status breakdown"), width="stretch")

trend = m.monthly_trend(view)
c5, c6 = st.columns(2)
c5.altair_chart(line(trend, "month", "flagged_share", "5. Share of accounts flagged, by service month",
                     fmt=".0%"), width="stretch")
c6.altair_chart(line(trend, "month", "awaiting_review",
                     "5b. Flagged accounts still awaiting review, by service month"),
                width="stretch")
st.caption("Months are complete calendar months before the as-of date.")

c7, c8 = st.columns(2)
c7.altair_chart(line(m.resolution_time_by_month(view), "resolved_month", "avg_days",
                     "6. Average days to resolve, by month resolved", fmt=".1f", y_title="days"),
                width="stretch")
c8.altair_chart(bar(m.exposure_by_risk(view), "risk_level", "exposure",
                    "7. Simulated $ on at-risk claims, by risk level", color=RISK_COLORS, fmt="$,.0f"),
                width="stretch")

# ---- Tables ---------------------------------------------------------------
st.subheader("Open workload by issue type")
st.caption("Issues on accounts that still need review. The top rows are where staff time goes.")
st.dataframe(m.issues_by_rule(view, open_only=True), hide_index=True, width="stretch")

st.subheader("Review queue")
st.caption("Accounts awaiting review, highest Module B priority score first. "
           "The score breakdown shows exactly how each score was added up.")
st.dataframe(m.review_queue(view, limit=None), hide_index=True, width="stretch",
             column_config={"exposure": st.column_config.NumberColumn("exposure", format="$%.2f")})

with st.expander("How these numbers are defined"):
    st.markdown(open(ROOT / "docs" / "dashboard_metrics.md", encoding="utf-8").read())
