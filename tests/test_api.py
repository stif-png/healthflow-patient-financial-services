"""Tests for the FastAPI backend: authentication, backend RBAC, audit logging, validation.

Each test gets a fresh app (in-memory audit log, simulated clock), logs in as
the role it needs and calls the API exactly like a browser or script would.
"""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from security.demo import SimulatedClock, run_demo

PASSWORD = "a long test passphrase"


@pytest.fixture
def clock():
    return SimulatedClock(datetime(2026, 12, 1, 9, 0))


@pytest.fixture
def client(clock):
    return TestClient(create_app(demo_password=PASSWORD, audit_log_path=None, clock=clock))


def state(client):
    return client.app.state.healthflow


def login(client, username, password=PASSWORD):
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def employee(client):
    return login(client, "employee1")


@pytest.fixture
def supervisor(client):
    return login(client, "supervisor1")


@pytest.fixture
def admin(client):
    return login(client, "admin1")


def last_event(client):
    return state(client).audit.events()[-1]


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
def test_health_is_public(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_login_returns_token_and_logs_success(client):
    r = client.post("/auth/login", json={"username": "employee1", "password": PASSWORD})
    body = r.json()
    assert r.status_code == 200 and body["token_type"] == "bearer"
    assert "password_hash" not in body["user"]
    e = last_event(client)
    assert (e.event_type, e.event_status, e.user_id) == ("login", "success", 1)


def test_wrong_password_and_unknown_user_look_identical(client):
    wrong = client.post("/auth/login", json={"username": "employee1", "password": "not the password"})
    unknown = client.post("/auth/login", json={"username": "nobody", "password": "not the password"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_failed_login_for_unknown_user_does_not_log_the_typed_username(client):
    client.post("/auth/login", json={"username": "MySecretPassw0rd", "password": "x"})
    e = last_event(client)
    assert e.event_type == "login_failed" and e.user_id is None and e.username is None
    assert "MySecretPassw0rd" not in str(e.to_dict())


def test_password_never_appears_in_the_audit_log(client):
    client.post("/auth/login", json={"username": "employee1", "password": "wrong but secret!"})
    login(client, "employee1")
    dump = str([e.to_dict() for e in state(client).audit.events()])
    assert PASSWORD not in dump and "wrong but secret!" not in dump


def test_five_failures_lock_the_account_and_admin_can_unlock(client, admin):
    for _ in range(5):
        client.post("/auth/login", json={"username": "employee2", "password": "not the password"})
    r = client.post("/auth/login", json={"username": "employee2", "password": PASSWORD})
    assert r.status_code == 401
    assert "user_locked" in [e.event_type for e in state(client).audit.events()]
    users = {u["username"]: u for u in client.get("/users", headers=admin).json()["users"]}
    assert users["employee2"]["account_status"] == "locked"
    client.patch("/users/2/status", headers=admin, json={"account_status": "active"})
    login(client, "employee2")


def test_disabled_user_cannot_log_in(client):
    r = client.post("/auth/login", json={"username": "employee6", "password": PASSWORD})
    assert r.status_code == 401


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-a-real-token"},
                                     {"Authorization": "Basic abc"}])
def test_missing_or_bad_token_is_401(client, headers):
    r = client.get("/accounts", headers=headers)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_logout_ends_the_session(client, employee):
    assert client.post("/auth/logout", headers=employee).status_code == 200
    assert client.get("/auth/me", headers=employee).status_code == 401


def test_session_expires_after_30_idle_minutes(client, clock, employee):
    clock.advance(31 * 60)
    assert client.get("/auth/me", headers=employee).status_code == 401


def test_me_lists_permissions(client, employee):
    body = client.get("/auth/me", headers=employee).json()
    assert body["role"] == "employee" and "accounts:view" in body["permissions"]


# ---------------------------------------------------------------------------
# Role-based access control, enforced on the backend
# ---------------------------------------------------------------------------
# Every protected route and which roles may use it.
ROUTES = [
    ("GET", "/accounts", {"employee", "supervisor"}),
    ("GET", "/accounts/HF-1001", {"employee", "supervisor"}),
    ("PATCH", "/accounts/HF-1001/status", {"employee", "supervisor"}),
    ("GET", "/dashboard/summary", {"supervisor"}),
    ("GET", "/reports/accounts.csv", {"supervisor"}),
    ("GET", "/activity", {"supervisor"}),
    ("GET", "/audit-logs", {"admin"}),
    ("GET", "/security/alerts", {"admin"}),
    ("GET", "/users", {"admin"}),
    ("GET", "/roles", {"admin"}),
    ("PATCH", "/users/1/role", {"admin"}),
    ("PATCH", "/users/1/status", {"admin"}),
    ("GET", "/settings/detection", {"admin"}),
    ("PUT", "/settings/detection", {"admin"}),
]
BODIES = {"/accounts/HF-1001/status": {"new_status": "under_review"},
          "/users/1/role": {"role": "employee"}, "/users/1/status": {"account_status": "active"},
          "/settings/detection": {}}
USERNAMES = {"employee": "employee3", "supervisor": "supervisor2", "admin": "admin1"}


def test_every_route_is_listed_here(client):
    """If someone adds a route, this test reminds them to add it to ROUTES."""
    public = {"/health", "/auth/login", "/auth/logout", "/auth/me"}
    app_routes = {(method.upper(), path)
                  for path, methods in client.app.openapi()["paths"].items() if path not in public
                  for method in methods}
    listed = {(m, p.replace("HF-1001", "{account_id}").replace("/users/1/", "/users/{user_id}/"))
              for m, p, _ in ROUTES}
    assert app_routes == listed


@pytest.mark.parametrize("role", ["employee", "supervisor", "admin"])
@pytest.mark.parametrize("method, path, allowed", ROUTES)
def test_role_permissions_on_every_route(client, role, method, path, allowed):
    headers = login(client, USERNAMES[role])
    r = client.request(method, path, headers=headers, json=BODIES.get(path))
    if role in allowed:
        assert r.status_code not in (401, 403), f"{role} should be allowed {method} {path}"
    else:
        assert r.status_code == 403, f"{role} should be denied {method} {path}"
        e = last_event(client)
        assert (e.event_type, e.event_status, e.username) == ("permission_denied", "denied",
                                                              USERNAMES[role])


def test_role_change_takes_effect_on_the_next_request(client, admin, employee):
    assert client.get("/dashboard/summary", headers=employee).status_code == 403
    r = client.patch("/users/1/role", headers=admin, json={"role": "supervisor"})
    assert r.status_code == 200 and r.json()["role"] == "supervisor"
    assert client.get("/dashboard/summary", headers=employee).status_code == 200
    changes = state(client).audit.events(event_type="user_role_changed")
    assert changes[0].details == {"target_user_id": 1, "previous_role": "employee",
                                  "new_role": "supervisor"}


def test_disabling_a_user_ends_their_sessions(client, admin, employee):
    client.patch("/users/1/status", headers=admin, json={"account_status": "disabled"})
    assert client.get("/accounts", headers=employee).status_code == 401


def test_admin_cannot_change_their_own_role_or_status(client, admin):
    assert client.patch("/users/9/role", headers=admin, json={"role": "employee"}).status_code == 400
    assert client.patch("/users/9/status", headers=admin,
                        json={"account_status": "disabled"}).status_code == 400


def test_admin_cannot_set_locked_directly(client, admin):
    r = client.patch("/users/1/status", headers=admin, json={"account_status": "locked"})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Accounts: data minimization, audit trail, review workflow
# ---------------------------------------------------------------------------
def test_account_list_has_no_patient_names(client, employee):
    body = client.get("/accounts?limit=5", headers=employee).json()
    assert body["count"] == 5
    assert set(body["accounts"][0]) == {"account_id", "account_status", "service_date",
                                        "risk_level", "priority_score", "issue_count",
                                        "needs_review"}


def test_account_list_is_sorted_by_priority(client, employee):
    scores = [a["priority_score"] for a in
              client.get("/accounts?limit=50", headers=employee).json()["accounts"]]
    assert scores == sorted(scores, reverse=True)


def test_account_detail_masks_policy_and_hides_contact_details(client, employee):
    body = client.get("/accounts/HF-1001", headers=employee).json()
    masked = body["insurance"]["policy_number_masked"]
    assert masked.startswith("*") and masked.endswith("2580")
    assert "phone" not in str(body) and "address" not in str(body)
    e = last_event(client)
    assert (e.event_type, e.account_id) == ("account_viewed", "HF-1001")


def test_account_detail_shows_issues_and_risk(client, employee):
    body = client.get("/accounts/HF-1133", headers=employee).json()
    assert body["risk_level"] == "High"
    assert {i["rule_id"] for i in body["issues"]} >= {"MISSING_AUTHORIZATION"}
    assert all(i["recommended_action"] for i in body["issues"])


def test_review_workflow_updates_status_history_and_log(client, employee):
    r = client.patch("/accounts/HF-1001/status", headers=employee,
                     json={"new_status": "under_review"})
    assert r.status_code == 200
    r = client.patch("/accounts/HF-1001/status", headers=employee,
                     json={"new_status": "resolved", "notes": "Billing code corrected."})
    assert r.json()["account_status"] == "resolved"
    detail = client.get("/accounts/HF-1001", headers=employee).json()
    assert detail["account_status"] == "resolved"
    assert [h["updated_status"] for h in detail["review_history"]] == ["under_review", "resolved"]
    updates = state(client).audit.events(event_type="account_updated")
    assert updates[-1].details == {"previous_status": "under_review", "new_status": "resolved",
                                   "has_notes": True}
    assert "Billing code corrected." not in str(updates[-1].to_dict())


def test_resolving_without_a_reason_is_refused(client, employee):
    client.patch("/accounts/HF-1001/status", headers=employee, json={"new_status": "under_review"})
    r = client.patch("/accounts/HF-1001/status", headers=employee, json={"new_status": "resolved"})
    assert r.status_code == 409 and "reason" in r.json()["detail"]


def test_invalid_transition_is_refused_and_logged(client, employee):
    # HF-1001 starts as pending_review, which cannot jump straight to closed.
    r = client.patch("/accounts/HF-1001/status", headers=employee,
                     json={"new_status": "closed", "notes": "x"})
    assert r.status_code == 409
    e = last_event(client)
    assert (e.event_type, e.event_status) == ("account_updated", "failure")


def test_status_change_shows_up_in_dashboard_numbers(client, employee, supervisor):
    before = client.get("/dashboard/summary", headers=supervisor).json()["reviewed"]
    client.patch("/accounts/HF-1001/status", headers=employee, json={"new_status": "under_review"})
    after = client.get("/dashboard/summary", headers=supervisor).json()["reviewed"]
    assert after == before + 1


def test_unknown_account_is_404_and_logged_without_the_id(client, employee):
    assert client.get("/accounts/HF-9999", headers=employee).status_code == 404
    e = last_event(client)
    assert (e.event_status, e.account_id, e.details) == ("failure", None, {"reason": "not_found"})


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bad_id", ["HF-1", "1001", "HF-1001'; DROP TABLE users;--",
                                    "hf-1001", "HF-10011111111"])
def test_malformed_account_ids_are_rejected(client, employee, bad_id):
    assert client.get(f"/accounts/{bad_id}", headers=employee).status_code in (404, 422)
    assert client.get(f"/accounts/{bad_id}", headers=employee).status_code != 200


@pytest.mark.parametrize("body", [
    {"new_status": "deleted"},                                        # not an allowed value
    {"new_status": 5},                                                # wrong type
    {"new_status": "under_review", "notes": "x" * 501},               # too long
    {"new_status": "under_review", "account_status": "closed"},       # unexpected field
    {},                                                               # missing field
])
def test_bad_status_updates_are_rejected(client, employee, body):
    assert client.patch("/accounts/HF-1001/status", headers=employee, json=body).status_code == 422


@pytest.mark.parametrize("body", [
    {"username": "employee1"},
    {"username": "x" * 51, "password": "y"},
    {"username": "employee1", "password": "y" * 129},
    {"username": "employee1", "password": PASSWORD, "role": "admin"},
])
def test_bad_login_bodies_are_rejected(client, body):
    assert client.post("/auth/login", json=body).status_code == 422


@pytest.mark.parametrize("query", ["limit=0", "limit=100000", "risk_level=Extreme",
                                   "account_status=deleted", "offset=-1"])
def test_bad_query_parameters_are_rejected(client, employee, query):
    assert client.get(f"/accounts?{query}", headers=employee).status_code == 422


# ---------------------------------------------------------------------------
# Supervisor and admin features
# ---------------------------------------------------------------------------
def test_export_is_csv_without_names_and_is_logged_with_its_size(client, supervisor):
    r = client.get("/reports/accounts.csv?limit=20", headers=supervisor)
    assert r.headers["content-type"].startswith("text/csv")
    lines = r.text.strip().splitlines()
    assert lines[0].startswith("account_id,") and len(lines) == 21
    assert "first_name" not in r.text and "last_name" not in r.text
    e = last_event(client)
    assert (e.event_type, e.details["record_count"]) == ("account_exported", 20)


def test_supervisor_activity_view_shows_account_events_only(client, employee, supervisor):
    client.get("/accounts/HF-1001", headers=employee)
    events = client.get("/activity", headers=supervisor).json()["events"]
    assert events and {e["event_type"] for e in events} <= {
        "account_list_viewed", "account_viewed", "account_updated", "account_exported"}


def test_audit_log_filters(client, admin, employee):
    client.get("/audit-logs", headers=employee)              # denied, logged
    body = client.get("/audit-logs?event_type=permission_denied", headers=admin).json()
    assert body["count"] == 1 and body["events"][0]["username"] == "employee1"
    assert client.get("/audit-logs?event_type=made_up", headers=admin).status_code == 422


def test_alerts_endpoint_raises_alerts_from_real_api_activity(client, admin):
    for _ in range(5):
        client.post("/auth/login", json={"username": "employee4", "password": "not the password"})
    alerts = client.get("/security/alerts", headers=admin).json()
    assert "not proof" in alerts["note"]
    assert [a["rule_id"] for a in alerts["alerts"]] == ["REPEATED_FAILED_LOGINS"]


def test_detection_settings_can_be_changed_and_change_is_logged(client, admin):
    r = client.put("/settings/detection", headers=admin, json={"lookup_threshold": 50})
    assert r.status_code == 200 and r.json()["lookup_threshold"] == 50
    e = last_event(client)
    assert e.details == {"setting": "lookup_threshold", "previous_value": 30, "new_value": 50}
    bad = client.put("/settings/detection", headers=admin,
                     json={"large_export_records": 900})      # bigger than the High threshold
    assert bad.status_code == 422


def test_demo_script_produces_one_alert_per_rule():
    result = run_demo(echo=lambda *_: None)
    rules = sorted(a["rule_id"] for a in result["alerts"])
    assert rules == ["EXCESSIVE_LOOKUPS", "LARGE_EXPORT", "OUTSIDE_WORKING_HOURS",
                     "REPEATED_FAILED_LOGINS", "RESTRICTED_ACCESS_ATTEMPTS"]
    late = [a for a in result["alerts"] if a["rule_id"] == "OUTSIDE_WORKING_HOURS"]
    assert [a["username"] for a in late] == ["employee4"]     # employee5's night shift is fine
