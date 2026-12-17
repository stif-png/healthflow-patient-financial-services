"""A scripted walk-through of Module D: run it to see the security controls work.

    python -m security.demo

It starts the real API in memory (FastAPI's TestClient, no server needed),
plays six staff members through one simulated day on 2026-12-01, and the
next morning logs in as the administrator to print the audit log summary and
the alerts.

Nothing is written to disk. The password is a random one made up for this
run, so no password is stored anywhere.

The day:
  09:00  employee1 opens 35 patient accounts in 7 minutes       -> EXCESSIVE_LOOKUPS
  09:30  someone types employee2's password wrong 5 times       -> REPEATED_FAILED_LOGINS, account locked
  10:00  employee3 tries the audit log, user list and alerts    -> 3 x 403, RESTRICTED_ACCESS_ATTEMPTS
  11:00  supervisor1 exports 300 accounts                       -> LARGE_EXPORT (High)
  23:15  employee4 logs in at night                             -> OUTSIDE_WORKING_HOURS
  23:20  employee5 logs in at night, but works 22:00-06:00      -> no alert
  next morning, 08:00: admin1 reads the audit log and the alerts
"""
import secrets
from collections import Counter
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.main import create_app


class SimulatedClock:
    """A clock we can move by hand, so the demo can 'live through' a whole day."""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def set(self, hour: int, minute: int = 0) -> None:
        self.now = self.now.replace(hour=hour, minute=minute, second=0)

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def run_demo(echo=print) -> dict:
    clock = SimulatedClock(datetime(2026, 12, 1, 8, 0))
    password = secrets.token_urlsafe(16)
    client = TestClient(create_app(demo_password=password, audit_log_path=None, clock=clock))

    def login(username, pw=password):
        r = client.post("/auth/login", json={"username": username, "password": pw})
        return {"Authorization": f"Bearer {r.json()['access_token']}"} if r.status_code == 200 else r

    echo("09:00  employee1 logs in and opens 35 accounts")
    clock.set(9, 0)
    h = login("employee1")
    ids = [a["account_id"] for a in client.get("/accounts?limit=35", headers=h).json()["accounts"]]
    for account_id in ids:
        clock.advance(12)
        client.get(f"/accounts/{account_id}", headers=h)

    echo("09:30  5 wrong passwords for employee2")
    clock.set(9, 30)
    for _ in range(5):
        clock.advance(20)
        r = login("employee2", "not-the-right-password")
    echo(f"       last answer: HTTP {r.status_code} {r.json()['detail']!r}")
    r = login("employee2")
    echo(f"       correct password now: HTTP {r.status_code} (account is locked)")

    echo("10:00  employee3 tries admin-only pages")
    clock.set(10, 0)
    h = login("employee3")
    for path in ("/audit-logs", "/users", "/security/alerts"):
        clock.advance(60)
        echo(f"       GET {path}: HTTP {client.get(path, headers=h).status_code}")

    echo("11:00  supervisor1 exports 300 accounts")
    clock.set(11, 0)
    h = login("supervisor1")
    r = client.get("/reports/accounts.csv?limit=300", headers=h)
    echo(f"       {len(r.text.splitlines()) - 1} rows downloaded")

    echo("23:15  employee4 logs in (works 07:00-19:00)")
    clock.set(23, 15)
    login("employee4")
    echo("23:20  employee5 logs in (night shift 22:00-06:00)")
    clock.set(23, 20)
    login("employee5")

    echo("Next morning, 08:00: admin1 reviews the log and the alerts")
    clock.advance(24 * 3600)
    clock.set(8, 0)
    h = login("admin1")
    events = client.get("/audit-logs?limit=5000", headers=h).json()["events"]
    alerts = client.get("/security/alerts", headers=h).json()["alerts"]

    echo("\nAudit log: %d events" % len(events))
    for (etype, status), n in sorted(Counter((e["event_type"], e["event_status"]) for e in events).items()):
        echo(f"  {etype:<22} {status:<8} {n}")
    echo(f"\nSecurity alerts: {len(alerts)} (indicators for human review, not proof)")
    for a in alerts:
        echo(f"\n[{a['severity']}] {a['rule_id']}  {a['timestamp']}  user: {a['username'] or '-'}")
        echo(f"  What happened: {a['description']}")
        echo(f"  Why flagged:   {a['reason']}")
        echo(f"  Next step:     {a['recommended_steps'][0]}")
    return {"events": events, "alerts": alerts}


if __name__ == "__main__":
    run_demo()
