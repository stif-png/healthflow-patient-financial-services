"""Module D: suspicious-activity alerts, read from the audit log.

This is a small, rule-based "security monitoring engine". Each rule looks at
audit events and raises an Alert when a pattern from the project brief shows up:

  EXCESSIVE_LOOKUPS          many patient accounts opened in a short time
  REPEATED_FAILED_LOGINS     many wrong passwords for one user or one address
  RESTRICTED_ACCESS_ATTEMPTS several "permission denied" events in a short time
  LARGE_EXPORT               one export with many records
  OUTSIDE_WORKING_HOURS      logins or account access outside a user's hours

Why rules instead of machine learning? Every alert can say exactly which rule
fired and why, which an investigator needs, and the thresholds are easy to
read and tune. The trade-off is that rules only catch patterns someone thought
of in advance.

Alerts are INDICATORS FOR HUMAN REVIEW, NOT PROOF of wrongdoing. A burst of
lookups may be a busy day; a late login may be approved overtime. Every alert
therefore comes with investigation steps instead of an automatic punishment.

How the "within N minutes" rules work (a sliding window):
events for one user are walked in time order while we keep the ones from the
last N minutes in a queue. When the queue reaches the threshold we raise one
alert and empty the queue, so a burst of 60 lookups with a threshold of 30
gives two alerts, not thirty-one.

Alerts are recomputed from the log whenever they are requested, so changing a
threshold applies to past events too. Storing alerts and tracking their review
status is planned.
"""
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, time, timedelta

from .audit_logging import (ACCOUNT_ACTIVITY_EVENTS, ACCOUNT_EXPORTED, ACCOUNT_VIEWED,
                            LOGIN, LOGIN_FAILED, PERMISSION_DENIED, AuditEvent)

HIGH = "High"
MEDIUM = "Medium"
LOW = "Low"
SEVERITY_ORDER = {HIGH: 0, MEDIUM: 1, LOW: 2}


@dataclass
class DetectionSettings:
    """Every threshold in one place. Administrators can change them through the API."""

    lookup_threshold: int = 30              # account views ...
    lookup_window_minutes: int = 10         # ... within this many minutes
    failed_login_threshold: int = 5         # wrong passwords ...
    failed_login_window_minutes: int = 15   # ... within this many minutes
    denied_threshold: int = 3               # permission-denied events ...
    denied_window_minutes: int = 30         # ... within this many minutes
    large_export_records: int = 100         # one export this big is Medium ...
    very_large_export_records: int = 250    # ... and this big is High
    check_working_hours: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    def updated(self, changes: dict) -> "DetectionSettings":
        """Return a copy with `changes` applied, after checking every value."""
        known = {f.name: f.type for f in fields(self)}
        data = self.to_dict()
        for key, value in changes.items():
            if key not in known:
                raise ValueError(f"Unknown setting {key!r}.")
            if known[key] in (bool, "bool"):
                if not isinstance(value, bool):
                    raise ValueError(f"{key} must be true or false.")
            elif isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10_000:
                raise ValueError(f"{key} must be a whole number from 1 to 10000.")
            data[key] = value
        if data["very_large_export_records"] < data["large_export_records"]:
            raise ValueError("very_large_export_records must be at least large_export_records.")
        return DetectionSettings(**data)


@dataclass(frozen=True)
class Alert:
    rule_id: str
    severity: str
    timestamp: datetime                 # when the pattern was completed
    user_id: int | None
    username: str | None
    description: str                    # what happened
    reason: str                         # why the rule fired (numbers and threshold)
    recommended_steps: tuple[str, ...]  # what a reviewer should check
    source: str | None = None
    event_ids: tuple[int, ...] = field(default=())   # audit log_ids behind the alert

    def to_dict(self) -> dict:
        data = asdict(self)
        data["timestamp"] = self.timestamp.isoformat(timespec="seconds")
        data["recommended_steps"] = list(self.recommended_steps)
        data["event_ids"] = list(self.event_ids)
        return data


def _who(event: AuditEvent) -> str:
    return event.username or (f"user {event.user_id}" if event.user_id else "an unknown username")


def _bursts(events: list[AuditEvent], threshold: int, window: timedelta):
    """Yield each group of `threshold` events that fall within `window` (see module docstring)."""
    recent: deque[AuditEvent] = deque()
    for event in sorted(events, key=lambda e: (e.timestamp, e.log_id)):
        recent.append(event)
        while event.timestamp - recent[0].timestamp > window:
            recent.popleft()
        if len(recent) >= threshold:
            yield list(recent)
            recent.clear()


def _group(events, key):
    groups = defaultdict(list)
    for e in events:
        groups[key(e)].append(e)
    return groups


# ---------------------------------------------------------------------------
# The five rules. Each takes audit events and returns a list of Alerts.
# ---------------------------------------------------------------------------
def excessive_lookups(events, s: DetectionSettings) -> list[Alert]:
    views = [e for e in events if e.event_type == ACCOUNT_VIEWED and e.user_id is not None]
    window = timedelta(minutes=s.lookup_window_minutes)
    alerts = []
    for _, user_events in _group(views, lambda e: e.user_id).items():
        for burst in _bursts(user_events, s.lookup_threshold, window):
            first, last = burst[0], burst[-1]
            minutes = max(1, round((last.timestamp - first.timestamp).total_seconds() / 60))
            accounts = len({e.account_id for e in burst})
            alerts.append(Alert(
                rule_id="EXCESSIVE_LOOKUPS", severity=MEDIUM, timestamp=last.timestamp,
                user_id=last.user_id, username=last.username,
                description=f"{_who(last)} opened {len(burst)} patient accounts "
                            f"({accounts} different) in about {minutes} minute(s).",
                reason=f"{len(burst)} account views within {s.lookup_window_minutes} minutes "
                       f"(threshold {s.lookup_threshold}).",
                recommended_steps=(
                    "Check whether the accounts were assigned to this user or part of their work queue.",
                    "Ask the user's supervisor whether a bulk review was planned.",
                    "Look for exports or status changes right after the lookups.",
                ),
                source=last.source, event_ids=tuple(e.log_id for e in burst)))
    return alerts


def repeated_failed_logins(events, s: DetectionSettings) -> list[Alert]:
    failures = [e for e in events if e.event_type == LOGIN_FAILED]
    window = timedelta(minutes=s.failed_login_window_minutes)
    alerts = []
    # Known usernames are grouped by user; unknown ones by source address, so
    # someone guessing many different usernames from one place is still caught.
    groups = _group(failures, lambda e: ("user", e.user_id) if e.user_id else ("source", e.source))
    for (kind, _), group in groups.items():
        for burst in _bursts(group, s.failed_login_threshold, window):
            last = burst[-1]
            target = _who(last) if kind == "user" else f"unknown usernames from {last.source or 'an unknown address'}"
            alerts.append(Alert(
                rule_id="REPEATED_FAILED_LOGINS", severity=HIGH, timestamp=last.timestamp,
                user_id=last.user_id if kind == "user" else None,
                username=last.username if kind == "user" else None,
                description=f"{len(burst)} failed login attempts for {target}.",
                reason=f"{len(burst)} failed logins within {s.failed_login_window_minutes} minutes "
                       f"(threshold {s.failed_login_threshold}).",
                recommended_steps=(
                    "Contact the user through a known channel to confirm whether it was them.",
                    "Check the source address of the attempts.",
                    "Keep the account locked and reset the password if the attempts were not theirs.",
                ),
                source=last.source, event_ids=tuple(e.log_id for e in burst)))
    return alerts


def restricted_access_attempts(events, s: DetectionSettings) -> list[Alert]:
    denied = [e for e in events if e.event_type == PERMISSION_DENIED and e.user_id is not None]
    window = timedelta(minutes=s.denied_window_minutes)
    alerts = []
    for _, group in _group(denied, lambda e: e.user_id).items():
        for burst in _bursts(group, s.denied_threshold, window):
            last = burst[-1]
            wanted = sorted({e.details.get("required_permission", "?") for e in burst})
            alerts.append(Alert(
                rule_id="RESTRICTED_ACCESS_ATTEMPTS", severity=MEDIUM, timestamp=last.timestamp,
                user_id=last.user_id, username=last.username,
                description=f"{_who(last)} tried {len(burst)} times to use features their role "
                            f"does not allow ({', '.join(wanted)}).",
                reason=f"{len(burst)} permission-denied events within {s.denied_window_minutes} "
                       f"minutes (threshold {s.denied_threshold}).",
                recommended_steps=(
                    "Check whether the user needs access for their job and should request it formally.",
                    "Review which actions were attempted and whether they were probing admin features.",
                    "Confirm the user's role is correct.",
                ),
                source=last.source, event_ids=tuple(e.log_id for e in burst)))
    return alerts


def large_exports(events, s: DetectionSettings) -> list[Alert]:
    alerts = []
    for e in events:
        if e.event_type != ACCOUNT_EXPORTED or e.event_status != "success":
            continue
        count = int(e.details.get("record_count") or 0)
        if count < s.large_export_records:
            continue
        severity = HIGH if count >= s.very_large_export_records else MEDIUM
        alerts.append(Alert(
            rule_id="LARGE_EXPORT", severity=severity, timestamp=e.timestamp,
            user_id=e.user_id, username=e.username,
            description=f"{_who(e)} exported {count} account records in one download.",
            reason=f"Export of {count} records (Medium from {s.large_export_records}, "
                   f"High from {s.very_large_export_records}).",
            recommended_steps=(
                "Confirm the export was for an approved report or audit.",
                "Check where the file was sent or stored.",
                "Compare with the user's usual export sizes.",
            ),
            source=e.source, event_ids=(e.log_id,)))
    return alerts


def _within_hours(moment: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= moment < end
    return moment >= start or moment < end           # overnight shift, e.g. 22:00-06:00


def outside_working_hours(events, s: DetectionSettings, users: dict) -> list[Alert]:
    """One Low alert per user per day with successful activity outside their hours."""
    if not s.check_working_hours:
        return []
    watched = {LOGIN} | ACCOUNT_ACTIVITY_EVENTS
    by_user_day = defaultdict(list)
    for e in events:
        user = users.get(e.user_id)
        if user is None or e.event_type not in watched or e.event_status != "success":
            continue
        if not _within_hours(e.timestamp.time(), user.work_start, user.work_end):
            by_user_day[(e.user_id, e.timestamp.date())].append(e)
    alerts = []
    for (user_id, day), group in sorted(by_user_day.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        user, first = users[user_id], group[0]
        hours = f"{user.work_start:%H:%M}-{user.work_end:%H:%M}"
        alerts.append(Alert(
            rule_id="OUTSIDE_WORKING_HOURS", severity=LOW, timestamp=first.timestamp,
            user_id=user_id, username=user.username,
            description=f"{user.username} was active at {first.timestamp:%H:%M} on {day}, "
                        f"outside their working hours ({hours}); {len(group)} event(s) that day.",
            reason=f"Activity outside configured working hours {hours}.",
            recommended_steps=(
                "Check whether overtime or an on-call shift was approved.",
                "Confirm the activity came from the user's usual location or device.",
            ),
            source=first.source, event_ids=tuple(e.log_id for e in group)))
    return alerts


def detect(events: list[AuditEvent], users: dict | None = None,
           settings: DetectionSettings | None = None) -> list[Alert]:
    """Run every rule. `users` maps user_id -> User (for working hours).

    Returns alerts most severe first, then newest first.
    """
    s = settings or DetectionSettings()
    users = users or {}
    alerts = (excessive_lookups(events, s) + repeated_failed_logins(events, s)
              + restricted_access_attempts(events, s) + large_exports(events, s)
              + outside_working_hours(events, s, users))
    alerts.sort(key=lambda a: a.timestamp, reverse=True)
    alerts.sort(key=lambda a: SEVERITY_ORDER[a.severity])
    return alerts
