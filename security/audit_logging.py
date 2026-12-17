"""Module D: audit logging. Who did what, to which account, when, and did it work?

An audit log is the system's memory of important actions. Security teams use
it to investigate ("who opened this account last Tuesday?") and the alert
rules in anomaly_detection.py read it to spot unusual behaviour.

Rules this file enforces:

1. APPEND-ONLY. There is a method to add an event and methods to read them.
   There is no method to edit or delete one, so a log entry cannot be quietly
   rewritten after the fact. (In PostgreSQL the same idea would be enforced by
   giving the app INSERT and SELECT rights on audit_logs, but not UPDATE or
   DELETE. That is planned.)

2. NO SENSITIVE VALUES. Each event stores identifiers (user ID, account ID),
   never patient names, birth dates, policy numbers or passwords. Extra
   details go through an ALLOW-LIST: only keys in ALLOWED_DETAIL_KEYS are
   kept, so a careless caller cannot leak data by passing the wrong thing.

3. BOUNDED SIZE. Text values are cut to MAX_TEXT_LENGTH, so a huge input
   cannot flood the log.

Each event has the fields the brief asks for: user ID, event type, timestamp,
account ID when relevant, the action performed and success or failure. It
also records the request's source address, which helps tell attackers apart
when the username they tried does not exist.

Events are kept in memory and, if a file path is given, appended to a JSON
Lines file (one JSON object per line), which survives a restart. The default
location, logs/, is ignored by git because account IDs are still internal data.
"""
import json
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

# --- Event types (the brief's examples, plus a few the API needs) ---
LOGIN = "login"
LOGIN_FAILED = "login_failed"
LOGOUT = "logout"
USER_LOCKED = "user_locked"
ACCOUNT_LIST_VIEWED = "account_list_viewed"
ACCOUNT_VIEWED = "account_viewed"              # "patient account accessed"
ACCOUNT_UPDATED = "account_updated"            # "patient financial information modified"
ACCOUNT_EXPORTED = "account_exported"
PERMISSION_DENIED = "permission_denied"
USER_ROLE_CHANGED = "user_role_changed"
USER_STATUS_CHANGED = "user_status_changed"
SETTINGS_CHANGED = "settings_changed"

EVENT_TYPES = (LOGIN, LOGIN_FAILED, LOGOUT, USER_LOCKED, ACCOUNT_LIST_VIEWED, ACCOUNT_VIEWED,
               ACCOUNT_UPDATED, ACCOUNT_EXPORTED, PERMISSION_DENIED, USER_ROLE_CHANGED,
               USER_STATUS_CHANGED, SETTINGS_CHANGED)

# Events about patient accounts. Supervisors see these as "employee activity".
ACCOUNT_ACTIVITY_EVENTS = frozenset({ACCOUNT_LIST_VIEWED, ACCOUNT_VIEWED,
                                     ACCOUNT_UPDATED, ACCOUNT_EXPORTED})

# --- Outcomes (match the CHECK constraint on audit_logs.event_status) ---
SUCCESS = "success"
FAILURE = "failure"
DENIED = "denied"
EVENT_STATUSES = (SUCCESS, FAILURE, DENIED)

# The only detail keys that are ever stored. Anything else is dropped.
ALLOWED_DETAIL_KEYS = frozenset({
    "reason",               # e.g. bad_password, account_locked
    "required_permission",  # for permission_denied
    "role",                 # the user's role at the time
    "previous_status", "new_status",
    "previous_role", "new_role",
    "target_user_id",       # for admin changes to another user
    "record_count",         # rows viewed or exported
    "filters",              # e.g. "risk_level=High"
    "setting", "previous_value", "new_value",
    "has_notes",            # whether notes were given; the note text itself is not logged
})
MAX_TEXT_LENGTH = 200


@dataclass(frozen=True)
class AuditEvent:
    log_id: int
    timestamp: datetime
    event_type: str
    event_status: str
    action: str                       # e.g. "PATCH /accounts/HF-1001/status"
    user_id: int | None = None        # None when the username did not exist
    username: str | None = None       # staff username (not patient data)
    account_id: str | None = None
    source: str | None = None         # client address, e.g. "127.0.0.1"
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["timestamp"] = self.timestamp.isoformat(timespec="seconds")
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "AuditEvent":
        data = dict(data)
        data["timestamp"] = datetime.fromisoformat(data["timestamp"])
        return cls(**data)


def _clip(value):
    if isinstance(value, str):
        return value[:MAX_TEXT_LENGTH]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:MAX_TEXT_LENGTH]


def sanitize_details(details: dict | None) -> dict:
    """Keep only allow-listed keys, with short simple values."""
    return {k: _clip(v) for k, v in (details or {}).items() if k in ALLOWED_DETAIL_KEYS}


class AuditLog:
    """Append-only list of AuditEvents, optionally mirrored to a JSON Lines file."""

    def __init__(self, path: str | Path | None = None, clock=datetime.now):
        self._lock = threading.Lock()
        self._events: list[AuditEvent] = []
        self.clock = clock
        self.path = Path(path) if path else None
        if self.path and self.path.exists():
            with self.path.open(encoding="utf-8") as f:
                self._events = [AuditEvent.from_dict(json.loads(line)) for line in f if line.strip()]

    def record(self, event_type: str, event_status: str, action: str, *,
               user_id: int | None = None, username: str | None = None,
               account_id: str | None = None, source: str | None = None,
               details: dict | None = None, timestamp: datetime | None = None) -> AuditEvent:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown audit event type {event_type!r}.")
        if event_status not in EVENT_STATUSES:
            raise ValueError(f"Unknown audit event status {event_status!r}.")
        with self._lock:
            event = AuditEvent(
                log_id=len(self._events) + 1,
                timestamp=(timestamp or self.clock()).replace(microsecond=0),
                event_type=event_type,
                event_status=event_status,
                action=_clip(action),
                user_id=user_id,
                username=_clip(username),
                account_id=_clip(account_id),
                source=_clip(source),
                details=sanitize_details(details),
            )
            self._events.append(event)
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(event.to_dict()) + "\n")
            return event

    def events(self, *, user_id: int | None = None, event_type: str | None = None,
               event_types=None, event_status: str | None = None,
               account_id: str | None = None, since: datetime | None = None,
               limit: int | None = None, newest_first: bool = False) -> list[AuditEvent]:
        """Read events, optionally filtered. Returns copies-by-value (events are frozen)."""
        with self._lock:
            rows = list(self._events)
        if user_id is not None:
            rows = [e for e in rows if e.user_id == user_id]
        if event_type is not None:
            rows = [e for e in rows if e.event_type == event_type]
        if event_types is not None:
            rows = [e for e in rows if e.event_type in event_types]
        if event_status is not None:
            rows = [e for e in rows if e.event_status == event_status]
        if account_id is not None:
            rows = [e for e in rows if e.account_id == account_id]
        if since is not None:
            rows = [e for e in rows if e.timestamp >= since]
        if newest_first:
            rows.reverse()
        return rows[:limit] if limit else rows

    def __len__(self) -> int:
        return len(self._events)
