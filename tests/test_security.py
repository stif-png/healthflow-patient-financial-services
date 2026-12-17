"""Tests for Module D's security building blocks (no web server involved).

The API tests (tests/test_api.py) check that the backend USES these pieces.
"""
from datetime import datetime, time, timedelta

import pytest

from security import anomaly_detection as ad
from security.audit_logging import (ACCOUNT_EXPORTED, ACCOUNT_VIEWED, DENIED, FAILURE, LOGIN,
                                    LOGIN_FAILED, PERMISSION_DENIED, SUCCESS, AuditLog,
                                    sanitize_details)
from security.authentication import (ACCOUNT_DISABLED, ACCOUNT_LOCKED, BAD_PASSWORD,
                                     MAX_FAILED_ATTEMPTS, UNKNOWN_USER, SessionStore, User,
                                     UserStore, hash_password, load_users, needs_rehash,
                                     validate_password_strength, verify_password)
from security.authorization import (ADMIN, EMPLOYEE, EXPORT_REPORTS, MANAGE_USERS, SUPERVISOR,
                                    UPDATE_ACCOUNT_STATUS, VIEW_ACCOUNTS, VIEW_AUDIT_LOG,
                                    PermissionDenied, has_permission, permission_matrix,
                                    permissions_for, require_permission)
from security.demo import SimulatedClock

PASSWORD = "a long test passphrase"
DAY = datetime(2026, 12, 1)


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------
def test_hash_is_argon2id_and_never_the_password():
    hashed = hash_password(PASSWORD)
    assert hashed.startswith("$argon2id$")
    assert PASSWORD not in hashed


def test_same_password_gets_different_hashes_because_of_the_salt():
    assert hash_password(PASSWORD) != hash_password(PASSWORD)


def test_verify_accepts_right_and_rejects_wrong_password():
    hashed = hash_password(PASSWORD)
    assert verify_password(hashed, PASSWORD)
    assert not verify_password(hashed, PASSWORD + "x")
    assert not verify_password(hashed, PASSWORD.upper())


@pytest.mark.parametrize("bad_hash", ["", "not-a-hash", "$argon2id$v=19$broken"])
def test_verify_never_raises_on_bad_hashes(bad_hash):
    assert verify_password(bad_hash, PASSWORD) is False


def test_verify_rejects_overlong_input_without_hashing_it():
    assert verify_password(hash_password(PASSWORD), "x" * 10_000) is False


@pytest.mark.parametrize("weak", ["short", "", "x" * 129, " padded passphrase "])
def test_password_rules(weak):
    with pytest.raises(ValueError):
        validate_password_strength(weak)


def test_fresh_hash_does_not_need_rehash():
    assert needs_rehash(hash_password(PASSWORD)) is False


# ---------------------------------------------------------------------------
# Users and login
# ---------------------------------------------------------------------------
def make_store():
    hashed = hash_password(PASSWORD)
    return UserStore([
        User(1, "employee1", EMPLOYEE, "active", hashed),
        User(2, "employee2", EMPLOYEE, "disabled", hashed),
        User(3, "admin1", ADMIN, "active", hashed),
    ])


def test_committed_users_file_has_no_password_hashes():
    users = load_users()
    assert users and all(u.password_hash == "" for u in users)
    assert {u.role for u in users} == {EMPLOYEE, SUPERVISOR, ADMIN}


def test_users_without_a_hash_cannot_log_in():
    store = UserStore(load_users())
    assert not store.authenticate("employee1", "").success
    assert not store.authenticate("employee1", PASSWORD).success


def test_demo_password_is_hashed_in_memory():
    users = load_users(demo_password=PASSWORD)
    assert all(u.password_hash.startswith("$argon2id$") for u in users)
    store = UserStore(users)
    assert store.authenticate("supervisor1", PASSWORD).success


def test_users_file_loads_working_hours_including_overnight_shift():
    by_name = {u.username: u for u in load_users()}
    assert by_name["employee1"].work_start == time(7, 0)
    assert by_name["employee5"].work_start == time(22, 0)
    assert by_name["employee5"].work_end == time(6, 0)


def test_password_hash_is_not_in_repr_or_public_view():
    user = User(1, "employee1", EMPLOYEE, "active", hash_password(PASSWORD))
    assert "argon2" not in repr(user)
    assert "password_hash" not in user.public()


def test_successful_login_is_case_insensitive_on_username():
    result = make_store().authenticate("Employee1", PASSWORD)
    assert result.success and result.user.user_id == 1


def test_unknown_user_and_wrong_password_give_different_reasons_for_the_log_only():
    store = make_store()
    assert store.authenticate("nobody", PASSWORD).reason == UNKNOWN_USER
    assert store.authenticate("employee1", "wrong password!").reason == BAD_PASSWORD


def test_disabled_user_cannot_log_in_even_with_right_password():
    result = make_store().authenticate("employee2", PASSWORD)
    assert not result.success and result.reason == ACCOUNT_DISABLED


def test_account_locks_after_max_failed_attempts():
    store = make_store()
    for attempt in range(1, MAX_FAILED_ATTEMPTS + 1):
        result = store.authenticate("employee1", "wrong password!")
        assert result.just_locked == (attempt == MAX_FAILED_ATTEMPTS)
    assert store.get(1).account_status == "locked"
    result = store.authenticate("employee1", PASSWORD)
    assert not result.success and result.reason == ACCOUNT_LOCKED


def test_successful_login_resets_the_failure_counter():
    store = make_store()
    for _ in range(MAX_FAILED_ATTEMPTS - 1):
        store.authenticate("employee1", "wrong password!")
    assert store.authenticate("employee1", PASSWORD).success
    assert store.failed_attempts(1) == 0


def test_unlocking_sets_active_and_resets_counter():
    store = make_store()
    for _ in range(MAX_FAILED_ATTEMPTS):
        store.authenticate("employee1", "wrong password!")
    store.set_status(1, "active")
    assert store.failed_attempts(1) == 0
    assert store.authenticate("employee1", PASSWORD).success


def test_set_role_rejects_unknown_roles():
    with pytest.raises(ValueError):
        make_store().set_role(1, "superuser")


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
def test_session_token_is_random_and_stored_only_as_digest():
    sessions = SessionStore()
    user = User(1, "employee1", EMPLOYEE)
    token_a, _ = sessions.create(user)
    token_b, _ = sessions.create(user)
    assert token_a != token_b and len(token_a) >= 40
    assert token_a not in sessions._sessions            # only the SHA-256 digest is kept
    assert sessions.resolve(token_a).user_id == 1


def test_session_expires_after_idle_time_and_slides_on_use():
    clock = SimulatedClock(DAY)
    sessions = SessionStore(idle_minutes=30, clock=clock)
    token, _ = sessions.create(User(1, "employee1", EMPLOYEE))
    clock.advance(29 * 60)
    assert sessions.resolve(token) is not None          # used at minute 29 -> extended
    clock.advance(29 * 60)
    assert sessions.resolve(token) is not None          # minute 58, still alive
    clock.advance(31 * 60)
    assert sessions.resolve(token) is None              # 31 idle minutes -> expired


def test_revoke_and_revoke_user():
    sessions = SessionStore()
    t1, _ = sessions.create(User(1, "a", EMPLOYEE))
    t2, _ = sessions.create(User(1, "a", EMPLOYEE))
    t3, _ = sessions.create(User(2, "b", EMPLOYEE))
    sessions.revoke(t1)
    assert sessions.resolve(t1) is None
    assert sessions.revoke_user(1) == 1
    assert sessions.resolve(t2) is None and sessions.resolve(t3) is not None


@pytest.mark.parametrize("token", ["", "garbage", "x" * 500])
def test_bad_tokens_resolve_to_nothing(token):
    assert SessionStore().resolve(token) is None


# ---------------------------------------------------------------------------
# Role-based access control
# ---------------------------------------------------------------------------
def test_employee_can_work_accounts_but_not_admin_or_export():
    assert has_permission(EMPLOYEE, VIEW_ACCOUNTS)
    assert has_permission(EMPLOYEE, UPDATE_ACCOUNT_STATUS)
    assert not has_permission(EMPLOYEE, EXPORT_REPORTS)
    assert not has_permission(EMPLOYEE, VIEW_AUDIT_LOG)
    assert not has_permission(EMPLOYEE, MANAGE_USERS)


def test_supervisor_has_everything_an_employee_has_plus_reports():
    assert permissions_for(EMPLOYEE) < permissions_for(SUPERVISOR)
    assert has_permission(SUPERVISOR, EXPORT_REPORTS)
    assert not has_permission(SUPERVISOR, VIEW_AUDIT_LOG)


def test_admin_manages_the_system_but_does_not_see_patient_accounts():
    assert has_permission(ADMIN, VIEW_AUDIT_LOG)
    assert has_permission(ADMIN, MANAGE_USERS)
    assert not has_permission(ADMIN, VIEW_ACCOUNTS)       # least privilege


def test_unknown_role_has_no_permissions():
    assert permissions_for("superuser") == frozenset()
    with pytest.raises(PermissionDenied):
        require_permission("superuser", VIEW_ACCOUNTS)


def test_require_permission_raises_with_details():
    require_permission(ADMIN, MANAGE_USERS)               # allowed: no exception
    with pytest.raises(PermissionDenied) as exc:
        require_permission(EMPLOYEE, MANAGE_USERS)
    assert exc.value.permission == MANAGE_USERS


def test_permission_matrix_covers_every_permission():
    rows = permission_matrix()
    assert {r["permission"] for r in rows} == set().union(*(permissions_for(r) for r in (EMPLOYEE, SUPERVISOR, ADMIN)))


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------
def test_audit_event_has_the_fields_the_brief_asks_for():
    log = AuditLog(clock=lambda: DAY)
    e = log.record(ACCOUNT_VIEWED, SUCCESS, "GET /accounts/HF-1001", user_id=1,
                   username="employee1", account_id="HF-1001", source="127.0.0.1")
    data = e.to_dict()
    for key in ("user_id", "event_type", "timestamp", "account_id", "action", "event_status"):
        assert key in data
    assert data["timestamp"] == "2026-12-01T00:00:00"


def test_details_are_allow_listed_so_sensitive_values_are_dropped():
    cleaned = sanitize_details({"reason": "bad_password", "password": "hunter2",
                                "date_of_birth": "1990-01-01", "policy_number": "ABC123"})
    assert cleaned == {"reason": "bad_password"}


def test_long_values_are_clipped():
    log = AuditLog()
    e = log.record(LOGIN, SUCCESS, "x" * 1000, details={"reason": "y" * 1000})
    assert len(e.action) == 200 and len(e.details["reason"]) == 200


def test_unknown_event_type_or_status_is_rejected():
    log = AuditLog()
    with pytest.raises(ValueError):
        log.record("deleted_everything", SUCCESS, "x")
    with pytest.raises(ValueError):
        log.record(LOGIN, "maybe", "x")


def test_audit_log_has_no_edit_or_delete_methods():
    public = {name for name in dir(AuditLog) if not name.startswith("_")}
    assert public == {"record", "events"}


def test_events_are_immutable():
    e = AuditLog().record(LOGIN, SUCCESS, "x")
    with pytest.raises(AttributeError):
        e.event_status = FAILURE


def test_filters_and_newest_first():
    log = AuditLog()
    log.record(LOGIN, SUCCESS, "a", user_id=1)
    log.record(LOGIN_FAILED, FAILURE, "b", user_id=2)
    log.record(ACCOUNT_VIEWED, SUCCESS, "c", user_id=1, account_id="HF-1001")
    assert [e.action for e in log.events(user_id=1)] == ["a", "c"]
    assert [e.action for e in log.events(event_status=FAILURE)] == ["b"]
    assert [e.action for e in log.events(newest_first=True, limit=2)] == ["c", "b"]


def test_jsonl_file_survives_a_restart(tmp_path):
    path = tmp_path / "logs" / "audit.jsonl"
    AuditLog(path).record(LOGIN, SUCCESS, "POST /auth/login", user_id=1, details={"role": "employee"})
    reopened = AuditLog(path)
    assert len(reopened) == 1 and reopened.events()[0].details == {"role": "employee"}
    reopened.record(LOGIN, SUCCESS, "again")
    assert reopened.events()[1].log_id == 2
    assert len(path.read_text().splitlines()) == 2


# ---------------------------------------------------------------------------
# Suspicious-activity detection
# ---------------------------------------------------------------------------
def at(hour, minute=0, second=0):
    return DAY.replace(hour=hour, minute=minute) + timedelta(seconds=second)


def events_for(spec):
    """spec: list of (event_type, status, timestamp, kwargs)."""
    log = AuditLog()
    for event_type, status, ts, kw in spec:
        log.record(event_type, status, "test", timestamp=ts, **kw)
    return log.events()


def views(n, user_id=1, start=at(9), every_seconds=10):
    return [(ACCOUNT_VIEWED, SUCCESS, start + timedelta(seconds=i * every_seconds),
             {"user_id": user_id, "username": f"user{user_id}", "account_id": f"HF-{1001 + i}"})
            for i in range(n)]


def test_excessive_lookups_fires_at_threshold_not_below():
    s = ad.DetectionSettings(lookup_threshold=30, lookup_window_minutes=10)
    assert ad.excessive_lookups(events_for(views(29)), s) == []
    alerts = ad.excessive_lookups(events_for(views(30)), s)
    assert len(alerts) == 1 and alerts[0].rule_id == "EXCESSIVE_LOOKUPS"
    assert len(alerts[0].event_ids) == 30


def test_lookups_spread_over_a_long_time_do_not_fire():
    s = ad.DetectionSettings(lookup_threshold=30, lookup_window_minutes=10)
    assert ad.excessive_lookups(events_for(views(60, every_seconds=60)), s) == []


def test_one_alert_per_burst_not_per_event():
    s = ad.DetectionSettings(lookup_threshold=30, lookup_window_minutes=10)
    assert len(ad.excessive_lookups(events_for(views(59)), s)) == 1
    assert len(ad.excessive_lookups(events_for(views(60)), s)) == 2


def test_lookups_are_counted_per_user():
    s = ad.DetectionSettings(lookup_threshold=30)
    assert ad.excessive_lookups(events_for(views(20, user_id=1) + views(20, user_id=2)), s) == []


def test_repeated_failed_logins_for_a_known_user():
    spec = [(LOGIN_FAILED, FAILURE, at(9, 0, i * 30), {"user_id": 4, "username": "employee4"})
            for i in range(5)]
    alerts = ad.repeated_failed_logins(events_for(spec), ad.DetectionSettings())
    assert len(alerts) == 1 and alerts[0].severity == ad.HIGH and alerts[0].user_id == 4


def test_failed_logins_for_unknown_usernames_are_grouped_by_source():
    spec = [(LOGIN_FAILED, FAILURE, at(9, 0, i * 30), {"source": "10.0.0.9"}) for i in range(5)]
    alerts = ad.repeated_failed_logins(events_for(spec), ad.DetectionSettings())
    assert len(alerts) == 1 and alerts[0].user_id is None and "10.0.0.9" in alerts[0].description


def test_restricted_access_attempts():
    spec = [(PERMISSION_DENIED, DENIED, at(10, i), {"user_id": 3, "username": "employee3",
             "details": {"required_permission": "audit:view"}}) for i in range(3)]
    alerts = ad.restricted_access_attempts(events_for(spec), ad.DetectionSettings())
    assert len(alerts) == 1 and "audit:view" in alerts[0].description


@pytest.mark.parametrize("count, severity", [(99, None), (100, ad.MEDIUM), (249, ad.MEDIUM), (250, ad.HIGH)])
def test_large_export_thresholds(count, severity):
    spec = [(ACCOUNT_EXPORTED, SUCCESS, at(11), {"user_id": 7, "details": {"record_count": count}})]
    alerts = ad.large_exports(events_for(spec), ad.DetectionSettings())
    assert [a.severity for a in alerts] == ([severity] if severity else [])


def test_outside_working_hours_and_overnight_shift():
    users = {1: User(1, "day", EMPLOYEE, work_start=time(7), work_end=time(19)),
             2: User(2, "night", EMPLOYEE, work_start=time(22), work_end=time(6))}
    spec = [(LOGIN, SUCCESS, at(9), {"user_id": 1}),        # day worker, in hours
            (LOGIN, SUCCESS, at(23), {"user_id": 1}),       # day worker, late -> alert
            (LOGIN, SUCCESS, at(23, 30), {"user_id": 1}),   # same day -> same alert
            (LOGIN, SUCCESS, at(23), {"user_id": 2}),       # night worker, in hours
            (LOGIN, SUCCESS, at(3), {"user_id": 2}),        # night worker, in hours
            (LOGIN, SUCCESS, at(12), {"user_id": 2})]       # night worker at noon -> alert
    alerts = ad.outside_working_hours(events_for(spec), ad.DetectionSettings(), users)
    assert sorted(a.username for a in alerts) == ["day", "night"]
    assert len(next(a for a in alerts if a.username == "day").event_ids) == 2


def test_working_hours_check_can_be_switched_off():
    users = {1: User(1, "day", EMPLOYEE)}
    spec = [(LOGIN, SUCCESS, at(23), {"user_id": 1})]
    assert ad.outside_working_hours(events_for(spec), ad.DetectionSettings(check_working_hours=False), users) == []


def test_detect_sorts_most_severe_first_and_every_alert_is_complete():
    spec = views(30) + [(ACCOUNT_EXPORTED, SUCCESS, at(11), {"user_id": 7, "details": {"record_count": 300}})]
    alerts = ad.detect(events_for(spec))
    assert [a.rule_id for a in alerts] == ["LARGE_EXPORT", "EXCESSIVE_LOOKUPS"]
    for a in alerts:
        d = a.to_dict()
        assert d["description"] and d["reason"] and d["recommended_steps"] and d["timestamp"]


def test_settings_updates_are_validated():
    s = ad.DetectionSettings()
    assert s.updated({"lookup_threshold": 50}).lookup_threshold == 50
    for bad in ({"lookup_threshold": 0}, {"lookup_threshold": "50"}, {"nope": 1},
                {"check_working_hours": 1}, {"large_export_records": 500}):
        with pytest.raises(ValueError):
            s.updated(bad)
