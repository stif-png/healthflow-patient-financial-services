"""Pydantic request schemas: the API's input validation.

Every request body is checked against one of these classes BEFORE any of our
code runs. Wrong types, unknown fields, values outside a fixed list and
over-long text are rejected with HTTP 422 and a description of the problem.

- `extra="forbid"` rejects fields we did not ask for, so a client cannot
  sneak in something like {"role": "admin"} on a request that should not
  change roles.
- `Literal[...]` limits a field to a fixed list of values.
- `max_length` and `ge`/`le` bound sizes, so huge inputs are refused cheaply.

Path and query parameters are validated in the route functions with
FastAPI's Path(...) and Query(...), for example account IDs must look like
HF-1234 (ACCOUNT_ID_PATTERN).
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from security.authentication import MAX_PASSWORD_LENGTH, MAX_USERNAME_LENGTH

ACCOUNT_ID_PATTERN = r"^HF-\d{4,6}$"
AccountStatus = Literal["open", "pending_review", "under_review", "resolved", "closed"]
RiskLevel = Literal["Critical", "High", "Medium", "Low", "No claim risk"]
Role = Literal["employee", "supervisor", "admin"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=MAX_USERNAME_LENGTH)
    # No strip here: spaces may be part of a password.
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class StatusUpdate(StrictModel):
    new_status: AccountStatus
    notes: str | None = Field(default=None, max_length=500)


class RoleUpdate(StrictModel):
    role: Role


class UserStatusUpdate(StrictModel):
    # "locked" is set only by the system after failed logins; admins unlock by setting "active".
    account_status: Literal["active", "disabled"]


class DetectionSettingsUpdate(StrictModel):
    """Change any subset of the alert thresholds. Omitted fields stay as they are."""

    lookup_threshold: int | None = Field(default=None, ge=1, le=10_000)
    lookup_window_minutes: int | None = Field(default=None, ge=1, le=10_000)
    failed_login_threshold: int | None = Field(default=None, ge=1, le=10_000)
    failed_login_window_minutes: int | None = Field(default=None, ge=1, le=10_000)
    denied_threshold: int | None = Field(default=None, ge=1, le=10_000)
    denied_window_minutes: int | None = Field(default=None, ge=1, le=10_000)
    large_export_records: int | None = Field(default=None, ge=1, le=10_000)
    very_large_export_records: int | None = Field(default=None, ge=1, le=10_000)
    check_working_hours: bool | None = None
