"""
HealthFlow synthetic data generator.

Creates a fictional dataset of patient financial accounts with deliberately
planted errors, so the validation and claim-risk modules have something to find.

EVERYTHING here is fake: names, dates of birth, policy numbers, providers and
dollar amounts are randomly generated. The error rates are testing targets from
the project brief, not real healthcare statistics.

Usage:
    python data/generate_data.py                       # 500 accounts, seed 42
    python data/generate_data.py --accounts 1000 --seed 7 --out data/sample_data

Output (one CSV per database table, plus an answer key):
    patients.csv, accounts.csv, insurance.csv, claims.csv, users.csv
    planted_issues.csv   <- which accounts were given which error, on purpose
                            (related_account_id names the original of a duplicate)

Only the Python standard library is used, so this runs before you install anything.
"""

from __future__ import annotations

import argparse
import csv
import random
import string
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

# ---------------------------------------------------------------------------
# 1. Error rates from the brief (section 7). Each one is a share of accounts.
# ---------------------------------------------------------------------------
ERROR_RATES = {
    "missing_insurance": 0.10,
    "expired_coverage": 0.08,
    "missing_authorization": 0.07,
    "duplicate_account": 0.05,
    "incomplete_billing": 0.05,
    # "Other simulated discrepancies" the brief mentions, kept small:
    "invalid_policy_format": 0.03,
    "conflicting_dates": 0.02,
    "missing_date_of_birth": 0.02,
}

# ---------------------------------------------------------------------------
# 2. Fictional reference data.
# ---------------------------------------------------------------------------
FIRST_NAMES = [
    "Avery", "Jordan", "Riley", "Morgan", "Casey", "Taylor", "Quinn", "Reese",
    "Skyler", "Rowan", "Elena", "Marcus", "Priya", "Daniel", "Amara", "Lucas",
    "Sofia", "Noah", "Hana", "Omar", "Grace", "Mateo", "Leah", "Samuel",
    "Nadia", "Isaac", "Zara", "Caleb", "Maya", "Elijah", "Ruth", "Tomas",
]
LAST_NAMES = [
    "Alder", "Brightwater", "Calloway", "Dunmore", "Ellison", "Fairbanks",
    "Garrow", "Hollis", "Ingram", "Jessup", "Kettering", "Lindqvist",
    "Marlowe", "Northcott", "Okafor", "Pemberton", "Quill", "Ravensworth",
    "Sterling", "Thorne", "Underhill", "Vance", "Whitlock", "Yardley",
]
STREETS = ["Maple Ave", "Cedar Ln", "Harbor Rd", "Elm St", "Ridge Way", "Orchard Ct"]
CITIES = ["Fairview", "Lakeside", "Brookfield", "Riverton", "Hillcrest"]

# Made-up insurers. None of these is meant to be a real company.
PROVIDERS = {
    "Bluepine Health Plan": "BPH",
    "Summit Mutual Assurance": "SMA",
    "Harborview Care Network": "HCN",
    "Northstar Health Co-op": "NHC",
    "Evergreen Benefit Trust": "EBT",
}

# Fictional service lines. requires_auth marks services that need prior authorization.
SERVICES = [
    # (billing_code, description, min_charge, max_charge, requires_auth)
    ("SVC-100", "Office visit", 120, 350, False),
    ("SVC-200", "Laboratory panel", 80, 600, False),
    ("SVC-300", "Diagnostic imaging", 400, 3500, True),
    ("SVC-400", "Outpatient procedure", 1500, 12000, True),
    ("SVC-500", "Emergency visit", 900, 8000, False),
    ("SVC-600", "Physical therapy series", 600, 4000, True),
]

ACCOUNT_STATUSES = ["open", "pending_review", "under_review", "resolved", "closed"]
CLAIM_STATUSES = ["not_submitted", "submitted", "pending", "paid", "denied"]
DENIAL_REASONS = [
    "Coverage terminated",
    "Missing prior authorization",
    "Duplicate claim",
    "Invalid subscriber information",
]
ROLES = ["employee", "supervisor", "admin"]

TODAY = date(2026, 12, 1)  # fixed "today" so every run with the same seed matches


# ---------------------------------------------------------------------------
# 3. Small helpers.
# ---------------------------------------------------------------------------
def random_date(rng: random.Random, start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def valid_policy_number(rng: random.Random, prefix: str) -> str:
    """Policy format used across HealthFlow: 3 uppercase letters + 9 digits."""
    return prefix + "".join(rng.choices(string.digits, k=9))


def invalid_policy_number(rng: random.Random) -> str:
    """Something that breaks the format above in a believable way."""
    return rng.choice([
        "".join(rng.choices(string.digits, k=7)),                # too short, no prefix
        "XX-" + "".join(rng.choices(string.digits, k=6)),        # wrong separator
        "pol" + "".join(rng.choices(string.digits, k=9)),        # lowercase prefix
    ])


@dataclass
class Dataset:
    patients: list[dict] = field(default_factory=list)
    accounts: list[dict] = field(default_factory=list)
    insurance: list[dict] = field(default_factory=list)
    claims: list[dict] = field(default_factory=list)
    users: list[dict] = field(default_factory=list)
    planted: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 4. Build one clean account (patient + account + insurance + claim).
# ---------------------------------------------------------------------------
def make_clean_record(rng: random.Random, n: int) -> dict:
    patient_id = f"P-{10000 + n}"
    account_id = f"HF-{1000 + n}"

    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    dob = random_date(rng, date(1940, 1, 1), date(2022, 12, 31))
    service_date = random_date(rng, date(2026, 1, 1), date(2026, 11, 25))
    code, desc, lo, hi, requires_auth = rng.choice(SERVICES)
    total = round(rng.uniform(lo, hi), 2)

    provider = rng.choice(list(PROVIDERS))
    cov_start = service_date - timedelta(days=rng.randint(30, 900))
    cov_end = service_date + timedelta(days=rng.randint(60, 700))

    claim_status = rng.choice(CLAIM_STATUSES)
    paid_share = {"paid": 1.0, "denied": 0.0}.get(claim_status, rng.uniform(0, 0.6))
    balance = round(total * (1 - paid_share), 2)
    submitted = None
    if claim_status != "not_submitted":
        submitted = service_date + timedelta(days=rng.randint(1, 20))
        submitted = min(submitted, TODAY)
    else:
        # A claim nobody has sent yet is normally for a recent visit. Move this
        # visit (and its coverage window with it) to 0-99 days before TODAY, so
        # a few claims sit near or past the simulated 90-day filing deadline
        # that Module B checks. The shift is computed, not drawn from rng, so
        # every other record for the same seed stays exactly the same.
        days_ago = service_date.toordinal() % 100
        shift = (TODAY - timedelta(days=days_ago)) - service_date
        service_date, cov_start, cov_end = (d + shift for d in (service_date, cov_start, cov_end))

    patient = {
        "patient_id": patient_id,
        "first_name": first,
        "last_name": last,
        "date_of_birth": dob.isoformat(),
        "phone": f"555-01{rng.randint(0, 99):02d}",  # 555-01xx is reserved for fiction
        "address": f"{rng.randint(10, 9999)} {rng.choice(STREETS)}, {rng.choice(CITIES)}",
    }
    account = {
        "account_id": account_id,
        "patient_id": patient_id,
        "service_date": service_date.isoformat(),
        "billing_code": code,
        "service_description": desc,
        "requires_authorization": requires_auth,
        "account_status": rng.choice(ACCOUNT_STATUSES),
        "total_charge": f"{total:.2f}",
        "outstanding_balance": f"{balance:.2f}",
        "created_at": datetime.combine(service_date, datetime.min.time()).isoformat(),
        "resolved_at": "",  # filled in by add_resolution_dates() for finished accounts
    }
    insurance = {
        "insurance_id": f"INS-{20000 + n}",
        "patient_id": patient_id,
        "provider_name": provider,
        "policy_number": valid_policy_number(rng, PROVIDERS[provider]),
        "subscriber_id": f"SUB-{rng.randint(100000, 999999)}",
        "coverage_start": cov_start.isoformat(),
        "coverage_end": cov_end.isoformat(),
    }
    claim = {
        "claim_id": f"CLM-{30000 + n}",
        "account_id": account_id,
        "submission_date": submitted.isoformat() if submitted else "",
        "claim_status": claim_status,
        "authorization_status": "approved" if requires_auth else "not_required",
        "claim_amount": f"{total:.2f}",
        "denial_reason": rng.choice(DENIAL_REASONS) if claim_status == "denied" else "",
    }
    return {"patient": patient, "account": account, "insurance": insurance, "claim": claim}


# ---------------------------------------------------------------------------
# 5. Functions that break a clean record on purpose. Each returns a note
#    describing exactly what was changed (that goes into planted_issues.csv).
# ---------------------------------------------------------------------------
def plant_missing_insurance(rng, rec):
    ins = rec["insurance"]
    which = rng.choice(["policy_number", "provider_name", "subscriber_id"])
    ins[which] = ""
    return f"{which} left blank"


def plant_expired_coverage(rng, rec):
    service = date.fromisoformat(rec["account"]["service_date"])
    ins = rec["insurance"]
    end = service - timedelta(days=rng.randint(1, 240))
    ins["coverage_end"] = end.isoformat()
    ins["coverage_start"] = (end - timedelta(days=rng.randint(180, 720))).isoformat()
    return f"coverage ended {ins['coverage_end']}, before service date {service}"


def plant_missing_authorization(rng, rec):
    # Switch to a service that needs authorization, then leave it unobtained.
    code, desc, lo, hi, _ = rng.choice([s for s in SERVICES if s[4]])
    total = round(rng.uniform(lo, hi), 2)
    acct, claim = rec["account"], rec["claim"]
    acct.update(billing_code=code, service_description=desc, requires_authorization=True,
                total_charge=f"{total:.2f}", outstanding_balance=f"{total:.2f}")
    claim.update(authorization_status=rng.choice(["missing", "pending"]),
                 claim_amount=f"{total:.2f}")
    return f"{code} requires authorization; status is {claim['authorization_status']}"


def plant_incomplete_billing(rng, rec):
    acct = rec["account"]
    which = rng.choice(["total_charge", "billing_code"])
    acct[which] = ""
    if which == "total_charge":
        rec["claim"]["claim_amount"] = ""
    return f"{which} left blank"


def plant_invalid_policy_format(rng, rec):
    rec["insurance"]["policy_number"] = invalid_policy_number(rng)
    return f"policy number '{rec['insurance']['policy_number']}' breaks the AAA999999999 format"


def plant_conflicting_dates(rng, rec):
    service = date.fromisoformat(rec["account"]["service_date"])
    bad = service - timedelta(days=rng.randint(1, 30))
    rec["claim"].update(submission_date=bad.isoformat(),
                        claim_status=rng.choice(["submitted", "pending"]))
    return f"claim submitted {bad}, before service date {service}"


def plant_missing_dob(rng, rec):
    rec["patient"]["date_of_birth"] = ""
    return "date_of_birth left blank"


PLANTERS = {
    "missing_insurance": plant_missing_insurance,
    "expired_coverage": plant_expired_coverage,
    "missing_authorization": plant_missing_authorization,
    "incomplete_billing": plant_incomplete_billing,
    "invalid_policy_format": plant_invalid_policy_format,
    "conflicting_dates": plant_conflicting_dates,
    "missing_date_of_birth": plant_missing_dob,
}


def make_duplicate(rng: random.Random, original: dict, n: int) -> dict:
    """
    A duplicate account candidate: the same person registered a second time,
    for the same visit, with small typing differences. Validation should flag
    it for manual review rather than delete it.
    """
    dup = make_clean_record(rng, n)
    p, op = dup["patient"], original["patient"]
    first, last = op["first_name"], op["last_name"]
    variation = rng.choice(["upper", "space", "typo", "same"])
    if variation == "upper":
        last = last.upper()
    elif variation == "space":
        first = first + " "
    elif variation == "typo" and len(last) > 3:
        i = rng.randint(1, len(last) - 2)
        last = last[:i] + last[i + 1] + last[i] + last[i + 2:]  # swap two letters
    p.update(first_name=first, last_name=last, date_of_birth=op["date_of_birth"],
             address=op["address"], phone=op["phone"])

    oa, a = original["account"], dup["account"]
    for key in ("service_date", "billing_code", "service_description",
                "requires_authorization", "total_charge", "outstanding_balance", "created_at"):
        a[key] = oa[key]
    # Same visit, so the claim details match too. Copying submission_date
    # matters: the service date was copied above, and a submission date
    # computed from the duplicate's own random visit could land before it.
    for key in ("submission_date", "claim_status", "authorization_status",
                "claim_amount", "denial_reason"):
        dup["claim"][key] = original["claim"][key]

    oi = original["insurance"]
    for key in ("provider_name", "policy_number", "subscriber_id", "coverage_start", "coverage_end"):
        dup["insurance"][key] = oi[key]
    return dup


def avoid_accidental_twins(records: list[dict]) -> None:
    """
    With random names, two different fictional people occasionally get the same
    name AND birthday. Validation would (correctly) flag them as a possible
    duplicate, but the answer key would call them clean. Shift the later one's
    birthday by a day until it is unique. No random numbers are drawn here, so
    the rest of the dataset for a given seed is unchanged.
    """
    seen = set()
    for rec in records:
        p = rec["patient"]
        dob = date.fromisoformat(p["date_of_birth"])
        while (p["first_name"], p["last_name"], dob) in seen:
            dob += timedelta(days=1)
        p["date_of_birth"] = dob.isoformat()
        seen.add((p["first_name"], p["last_name"], dob))


RESOLVED_STATUSES = ("resolved", "closed")


def add_resolution_dates(records: list[dict]) -> None:
    """
    Give every resolved or closed account the date it was finished, so the
    dashboard can show average time to resolve. The number of days (1-45) is
    computed from the account number, not drawn from rng, so every other value
    for a given seed stays exactly the same as before this column existed.
    A resolution date never goes past TODAY.
    """
    for rec in records:
        a = rec["account"]
        if a["account_status"] not in RESOLVED_STATUSES:
            a["resolved_at"] = ""
            continue
        created = datetime.fromisoformat(a["created_at"])
        n = int(a["account_id"].split("-")[1])
        days = 1 + (n * 7) % 45
        a["resolved_at"] = min(created + timedelta(days=days),
                               datetime.combine(TODAY, datetime.min.time())).isoformat()


# ---------------------------------------------------------------------------
# 6. Put it all together.
# ---------------------------------------------------------------------------
def build_dataset(n_accounts: int, seed: int) -> Dataset:
    rng = random.Random(seed)
    data = Dataset()

    # Exact counts per error type, e.g. 10% of 500 = 50.
    counts = {kind: round(rate * n_accounts) for kind, rate in ERROR_RATES.items()}
    n_duplicates = counts.pop("duplicate_account")
    n_originals = n_accounts - n_duplicates

    records = [make_clean_record(rng, i + 1) for i in range(n_originals)]
    avoid_accidental_twins(records)

    # Give each planted error to a different account, so every bad account has
    # exactly one known problem. That keeps the answer key easy to test against.
    pool = list(range(n_originals))
    rng.shuffle(pool)
    for kind, count in counts.items():
        for _ in range(count):
            idx = pool.pop()
            note = PLANTERS[kind](rng, records[idx])
            data.planted.append({"account_id": records[idx]["account"]["account_id"],
                                 "issue_type": kind, "detail": note,
                                 "related_account_id": ""})

    # Duplicates copy a clean account that has not been given another error.
    clean_left = pool[:]
    for k in range(n_duplicates):
        orig = records[clean_left.pop()]
        dup = make_duplicate(rng, orig, n_originals + k + 1)
        records.append(dup)
        data.planted.append({"account_id": dup["account"]["account_id"],
                             "issue_type": "duplicate_account",
                             "detail": f"likely duplicate of {orig['account']['account_id']}",
                             "related_account_id": orig["account"]["account_id"]})

    add_resolution_dates(records)
    rng.shuffle(records)  # so problems are not clumped at the end of the file
    for rec in records:
        data.patients.append(rec["patient"])
        data.accounts.append(rec["account"])
        data.insurance.append(rec["insurance"])
        data.claims.append(rec["claim"])
    for table in (data.patients, data.accounts, data.insurance, data.claims):
        table.sort(key=lambda row: next(iter(row.values())))
    data.planted.sort(key=lambda row: row["account_id"])

    # A few staff accounts for the security module (Module D). Passwords are
    # NOT set here: a hash of a password everyone knows would be as good as the
    # password. security/authentication.py hashes a local demo password from
    # .env at startup instead. work_start/work_end are each user's configured
    # working hours; employee5 works an overnight shift (22:00-06:00).
    staff = [("employee", 6), ("supervisor", 2), ("admin", 1)]
    uid = 1
    for role, how_many in staff:
        for i in range(how_many):
            night_shift = role == "employee" and i == 4
            data.users.append({
                "user_id": uid,
                "username": f"{role}{i + 1}",
                "password_hash": "",
                "role": role,
                "account_status": "disabled" if (role == "employee" and i == 5) else "active",
                "work_start": "22:00" if night_shift else ("06:00" if role == "admin" else "07:00"),
                "work_end": "06:00" if night_shift else ("20:00" if role == "admin" else "19:00"),
            })
            uid += 1
    return data


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def print_summary(data: Dataset) -> None:
    total = len(data.accounts)
    print(f"Generated {total} accounts for {len(data.patients)} patient records.\n")
    print(f"{'Planted issue':<24}{'Accounts':>9}{'Share':>8}")
    by_type: dict[str, int] = {}
    for row in data.planted:
        by_type[row["issue_type"]] = by_type.get(row["issue_type"], 0) + 1
    for kind in ERROR_RATES:
        c = by_type.get(kind, 0)
        print(f"{kind:<24}{c:>9}{c / total:>8.1%}")
    clean = total - len(data.planted)
    print(f"{'(no planted issue)':<24}{clean:>9}{clean / total:>8.1%}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate HealthFlow synthetic data.")
    parser.add_argument("--accounts", type=int, default=500)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path,
                        default=Path(__file__).resolve().parent / "sample_data")
    args = parser.parse_args()

    data = build_dataset(args.accounts, args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    for name in ("patients", "accounts", "insurance", "claims", "users", "planted"):
        filename = "planted_issues.csv" if name == "planted" else f"{name}.csv"
        write_csv(args.out / filename, getattr(data, name))
    print_summary(data)
    print(f"\nCSV files written to {args.out}")


if __name__ == "__main__":
    main()
