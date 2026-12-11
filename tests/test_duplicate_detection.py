import pandas as pd

from validation.duplicate_detection import find_duplicate_accounts, find_duplicate_patients


def make_df(clean_record, *changes):
    rows = []
    for i, change in enumerate(changes):
        row = dict(clean_record, account_id=f"HF-{i}", patient_id=f"P-{i}",
                   service_date=f"2026-01-{i + 1:02d}")
        row.update(change)
        rows.append(row)
    return pd.DataFrame(rows)


def test_same_person_registered_twice_is_flagged(clean_record):
    df = make_df(clean_record, {}, {"first_name": "AVERY", "last_name": " Lockwood "})
    issues = find_duplicate_patients(df)
    assert sorted(i.account_id for i in issues) == ["HF-0", "HF-1"]
    assert all(i.rule_id == "POSSIBLE_DUPLICATE_PATIENT" for i in issues)


def test_different_birthdays_are_not_duplicates(clean_record):
    df = make_df(clean_record, {}, {"date_of_birth": "1990-01-01"})
    assert find_duplicate_patients(df) == []


def test_same_patient_id_is_not_a_duplicate_patient(clean_record):
    # Two visits by one patient are normal, not a re-registration.
    df = make_df(clean_record, {"patient_id": "P-1"}, {"patient_id": "P-1"})
    assert find_duplicate_patients(df) == []


def test_blank_names_are_not_matched(clean_record):
    df = make_df(clean_record, {"first_name": ""}, {"first_name": ""})
    assert find_duplicate_patients(df) == []


def test_same_visit_entered_twice_is_flagged(clean_record):
    same = {"patient_id": "P-1", "service_date": "2026-03-10"}
    df = make_df(clean_record, same, same, {"patient_id": "P-1"})
    issues = find_duplicate_accounts(df)
    assert sorted(i.account_id for i in issues) == ["HF-0", "HF-1"]


def test_same_visit_under_a_new_patient_id_is_flagged(clean_record):
    # Re-registered with a typo in the name: name matching misses it,
    # but same DOB + service date + charge still catches the duplicate visit.
    same = {"service_date": "2026-03-10"}
    df = make_df(clean_record, same, dict(same, last_name="Lcokwood"))
    issues = find_duplicate_accounts(df)
    assert sorted(i.account_id for i in issues) == ["HF-0", "HF-1"]
    assert find_duplicate_patients(df) == []


def test_each_duplicate_account_is_reported_once(clean_record):
    # Matches on BOTH patient_id and DOB must not produce two issues.
    same = {"patient_id": "P-1", "service_date": "2026-03-10"}
    issues = find_duplicate_accounts(make_df(clean_record, same, same))
    assert len(issues) == 2
