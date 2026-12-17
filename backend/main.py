"""FastAPI application: the backend that enforces HealthFlow's security rules.

Run it locally:

    uvicorn backend.main:app --reload
    # then open http://localhost:8000/docs for interactive API docs

Settings come from environment variables (put them in .env, see .env.example):

    HEALTHFLOW_DEMO_PASSWORD  local demo password for every sample user (min 12 chars).
                              Without it nobody can log in, because users.csv
                              deliberately has no password hashes.
    AUDIT_LOG_PATH            where the audit log is appended (default logs/audit_log.jsonl,
                              ignored by git). Set to an empty value to keep it in memory only.

`create_app()` builds a fresh app. Tests call it with their own data folder,
clock and settings, so each test starts from a clean state.
"""
import os
from datetime import date, datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI

from dashboard.metrics import DEFAULT_DATA, GENERATOR_TODAY
from security.anomaly_detection import DetectionSettings
from security.audit_logging import AuditLog
from security.authentication import (DEFAULT_USERS_FILE, SESSION_IDLE_MINUTES, SessionStore,
                                     UserStore, load_users, validate_password_strength)

from .dependencies import AppState
from .routes import accounts, admin, auth, reports
from .services.account_service import AccountService

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AUDIT_LOG = REPO_ROOT / "logs" / "audit_log.jsonl"


def create_app(*, users_file=DEFAULT_USERS_FILE, data_dir=DEFAULT_DATA,
               demo_password: str | None = None, audit_log_path=None,
               clock=datetime.now, as_of: date = GENERATOR_TODAY,
               session_idle_minutes: int = SESSION_IDLE_MINUTES,
               detection: DetectionSettings | None = None) -> FastAPI:
    app = FastAPI(
        title="HealthFlow API",
        description="Synthetic-data portfolio project. Backend role-based access control, "
                    "audit logging and suspicious-activity alerts (Module D). "
                    "Not a production or compliant system.",
        version="0.4.0",
    )
    app.state.healthflow = AppState(
        users=UserStore(load_users(users_file, demo_password)),
        sessions=SessionStore(session_idle_minutes, clock=clock),
        audit=AuditLog(audit_log_path, clock=clock),
        accounts=AccountService(data_dir, as_of),
        detection=detection or DetectionSettings(),
        clock=clock,
    )
    for module in (auth, accounts, reports, admin):
        app.include_router(module.router)

    @app.get("/health", tags=["status"])
    def health():
        """Public. Says the API is up, nothing else."""
        return {"status": "ok"}

    return app


def app_from_environment() -> FastAPI:
    load_dotenv(REPO_ROOT / ".env")
    demo_password = os.getenv("HEALTHFLOW_DEMO_PASSWORD") or None
    if demo_password:
        try:
            validate_password_strength(demo_password)
        except ValueError as exc:
            raise SystemExit(f"HEALTHFLOW_DEMO_PASSWORD in .env is not usable: {exc}")
    audit_path = os.getenv("AUDIT_LOG_PATH", str(DEFAULT_AUDIT_LOG)).strip()
    if audit_path and not Path(audit_path).is_absolute():
        audit_path = REPO_ROOT / audit_path          # relative to the repo, not the current folder
    return create_app(demo_password=demo_password, audit_log_path=audit_path or None)


app = app_from_environment()
