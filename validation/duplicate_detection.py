"""Find accounts that may belong to the same patient or be entered twice.

These checks compare records to EACH OTHER, so unlike the other checks they
take the whole table (a pandas DataFrame) instead of one record.
"""
import pandas as pd

from .models import MEDIUM, Issue


def _normalize(series: pd.Series) -> pd.Series:
    """'  Smith ' and 'SMITH' should compare equal."""
    return series.fillna("").astype(str).str.strip().str.lower()


def find_duplicate_patients(df: pd.DataFrame) -> list[Issue]:
    """Same first name + last name + date of birth, but DIFFERENT patient_id.

    That usually means the patient was registered twice and now has two
    medical record numbers. A person must review it: two real people can
    share a name and birthday.
    """
    work = pd.DataFrame({
        "account_id": df["account_id"],
        "patient_id": df["patient_id"],
        "key": _normalize(df["first_name"]) + "|" + _normalize(df["last_name"])
               + "|" + _normalize(df["date_of_birth"]),
    })
    # Records without a name or DOB can't be compared reliably.
    work = work[~work["key"].str.contains(r"^\||\|\||\|$", regex=True)]

    issues = []
    for _, group in work.groupby("key"):
        if group["patient_id"].nunique() < 2:
            continue
        for row in group.itertuples():
            others = sorted(set(group["account_id"]) - {row.account_id})
            issues.append(Issue(
                account_id=row.account_id,
                rule_id="POSSIBLE_DUPLICATE_PATIENT",
                category="Duplicate record",
                severity=MEDIUM,
                field="patient_id",
                explanation=f"Same name and date of birth as account(s) "
                            f"{', '.join(others)}, but under a different patient ID. "
                            "The patient may have been registered twice.",
                recommended_action="Compare demographics and insurance on the matching "
                                   "accounts; merge the patient records if they are "
                                   "the same person.",
            ))
    return issues


def find_duplicate_accounts(df: pd.DataFrame) -> list[Issue]:
    """The same visit entered on more than one account.

    Two accounts match when they have the same service date and total charge
    AND point at the same person, which we judge two ways:
      - the same patient_id (visit keyed in twice), or
      - the same date of birth (patient re-registered under a new ID,
        often with a typo in the name, so name matching alone misses it).
    Either pattern could lead to a duplicate claim.
    """
    matches: dict[str, set[str]] = {}
    for person_col in ("patient_id", "date_of_birth"):
        cols = [person_col, "service_date", "total_charge"]
        keyed = df.assign(**{c: _normalize(df[c]) for c in cols})
        keyed = keyed[(keyed[cols] != "").all(axis=1)]   # blanks can't be compared
        for _, group in keyed.groupby(cols):
            if len(group) < 2:
                continue
            ids = set(group["account_id"])
            for account_id in ids:
                matches.setdefault(account_id, set()).update(ids - {account_id})

    issues = []
    for account_id in sorted(matches):
        issues.append(Issue(
            account_id=account_id,
            rule_id="POSSIBLE_DUPLICATE_ACCOUNT",
            category="Duplicate record",
            severity=MEDIUM,
            field="account_id",
            explanation=f"Same person (patient ID or date of birth), service date and "
                        f"charge as account(s) {', '.join(sorted(matches[account_id]))}. "
                        "The visit may have been entered twice.",
            recommended_action="Check the encounter record; void the extra account "
                               "before any claim is submitted.",
        ))
    return issues
