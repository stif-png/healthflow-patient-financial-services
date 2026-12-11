from validation.engine import load_from_tables, validate_accounts
from validation.report import build_report


def test_report_has_summary_and_explanations():
    df = load_from_tables("data/sample_data")
    text = build_report(df, validate_accounts(df), limit=2)
    assert "Accounts checked:        500" in text
    assert "Account ID: HF-" in text
    assert "Why:" in text and "Recommended action:" in text
    assert text.count("Account ID:") == 2
