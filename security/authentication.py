"""Module D: who are you? Password hashing, user accounts, login and sessions.

Authentication answers "who is this person?". Authorization (authorization.py)
answers the next question, "what may they do?". Keeping the two apart means a
bug in one does not quietly break the other.

The four ideas in this file:

1. PASSWORDS ARE HASHED, NEVER STORED.
   A hash is a one-way function: easy to compute from the password, practically
   impossible to reverse. At login we hash what the user typed and compare.
   HealthFlow uses Argon2id (the argon2-cffi library), the algorithm OWASP
   recommends first for password storage. It is deliberately SLOW and uses a lot
   of memory, so an attacker who steals the hashes can only test a few guesses
   per second instead of billions. Each hash also contains a random "salt", so
   two users with the same password get different hashes.

   Hashing is not encryption. Encrypted data can be decrypted with a key; a
   password hash cannot be "decrypted" by anyone, including us.

2. LOGIN FAILURES LOOK THE SAME FROM OUTSIDE.
   "Unknown username" and "wrong password" return the same message, and an
   unknown username still costs one hash check, so an attacker cannot use the
   answer (or how long it took) to learn which usernames exist.

3. REPEATED FAILURES LOCK THE ACCOUNT.
   After MAX_FAILED_ATTEMPTS wrong passwords in a row the account is locked
   until an administrator unlocks it. This stops online password guessing.

4. A LOGIN CREATES A SESSION TOKEN.
   The user proves their password once and gets a long random token, which
   they send with every later request. The server keeps only a SHA-256 hash of
   the token, so a leaked session table cannot be replayed. Tokens expire after
   a period of inactivity and are deleted at logout.

Everything here is in memory. Storing users and sessions in PostgreSQL is
planned (see docs/security_design.md).
"""
import csv
import hashlib
import secrets
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .authorization import ROLES

DEFAULT_USERS_FILE = Path(__file__).resolve().parent.parent / "data" / "sample_data" / "users.csv"

# Password rules. A long passphrase beats a short "complex" password, so we
# ask for length and do not force symbols. The upper limit stops someone from
# sending a 10 MB "password" to make the server spend time hashing it.
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
MAX_USERNAME_LENGTH = 50

MAX_FAILED_ATTEMPTS = 5
SESSION_IDLE_MINUTES = 30

ACTIVE, DISABLED, LOCKED = "active", "disabled", "locked"
ACCOUNT_STATUSES = (ACTIVE, DISABLED, LOCKED)

# argon2-cffi's defaults follow RFC 9106's recommended Argon2id settings.
_hasher = PasswordHasher()


# ---------------------------------------------------------------------------
# 1. Password hashing
# ---------------------------------------------------------------------------
def validate_password_strength(password: str) -> None:
    """Raise ValueError if a NEW password breaks the rules. Used when setting one."""
    if not isinstance(password, str):
        raise ValueError("Password must be text.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters.")
    if password.strip() != password or password.strip() == "":
        raise ValueError("Password must not start or end with spaces.")


def hash_password(password: str) -> str:
    """Return an Argon2id hash such as '$argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>'.

    The string records the algorithm, its settings and the salt, so verify
    needs nothing else.
    """
    validate_password_strength(password)
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    """True only if `password` matches `password_hash`. Never raises for bad input."""
    if not password_hash or not isinstance(password, str) or len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True if the hash was made with weaker settings than today's defaults."""
    return _hasher.check_needs_rehash(password_hash)


# A hash of a random throwaway password. Unknown usernames are checked against
# it so a failed login takes the same time whether or not the user exists.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


# ---------------------------------------------------------------------------
# 2. Users
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class User:
    user_id: int
    username: str
    role: str
    account_status: str = ACTIVE
    password_hash: str = field(default="", repr=False)   # repr=False keeps it out of prints/logs
    work_start: time = time(7, 0)
    work_end: time = time(19, 0)

    @property
    def is_active(self) -> bool:
        return self.account_status == ACTIVE

    def public(self) -> dict:
        """What the API may show about a user. Never includes the hash."""
        return {
            "user_id": self.user_id,
            "username": self.username,
            "role": self.role,
            "account_status": self.account_status,
            "work_start": self.work_start.strftime("%H:%M"),
            "work_end": self.work_end.strftime("%H:%M"),
        }


def _parse_time(value: str, default: time) -> time:
    value = (value or "").strip()
    return time.fromisoformat(value) if value else default


def load_users(path=DEFAULT_USERS_FILE, demo_password: str | None = None) -> list[User]:
    """Read users.csv into User objects.

    The committed users.csv has NO password hashes, because a hash of a
    password everyone knows is as good as the password itself. For a local
    demo, pass `demo_password` (the API reads it from HEALTHFLOW_DEMO_PASSWORD
    in .env) and every user without a hash gets a hash of it, in memory only.
    Without it, those users simply cannot log in.
    """
    demo_hash = hash_password(demo_password) if demo_password else ""
    users = []
    with Path(path).open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            role = row["role"].strip()
            status = row.get("account_status", ACTIVE).strip() or ACTIVE
            if role not in ROLES:
                raise ValueError(f"users.csv: unknown role {role!r} for {row['username']!r}")
            if status not in ACCOUNT_STATUSES:
                raise ValueError(f"users.csv: unknown status {status!r} for {row['username']!r}")
            users.append(User(
                user_id=int(row["user_id"]),
                username=row["username"].strip(),
                role=role,
                account_status=status,
                password_hash=row.get("password_hash", "").strip() or demo_hash,
                work_start=_parse_time(row.get("work_start", ""), time(7, 0)),
                work_end=_parse_time(row.get("work_end", ""), time(19, 0)),
            ))
    return users


# ---------------------------------------------------------------------------
# 3. Login
# ---------------------------------------------------------------------------
# Reasons are for the AUDIT LOG only. The user always sees one generic message.
OK = "ok"
UNKNOWN_USER = "unknown_user"
BAD_PASSWORD = "bad_password"
ACCOUNT_DISABLED = "account_disabled"
ACCOUNT_LOCKED = "account_locked"
GENERIC_LOGIN_ERROR = "Invalid username or password."


@dataclass(frozen=True)
class LoginResult:
    success: bool
    reason: str                  # one of the constants above
    user: User | None = None     # set whenever the username exists
    just_locked: bool = False    # this attempt caused the lockout


class UserStore:
    """Holds users in memory and handles login attempts and admin changes.

    A lock (threading.Lock) protects the data because the web server may run
    two requests at the same moment.
    """

    def __init__(self, users: list[User]):
        self._lock = threading.Lock()
        self._users = {u.user_id: u for u in users}
        self._failed = {u.user_id: 0 for u in users}

    # --- reading ---
    def all(self) -> list[User]:
        return sorted(self._users.values(), key=lambda u: u.user_id)

    def get(self, user_id: int) -> User | None:
        return self._users.get(user_id)

    def find(self, username: str) -> User | None:
        wanted = (username or "").strip().lower()
        return next((u for u in self._users.values() if u.username.lower() == wanted), None)

    def failed_attempts(self, user_id: int) -> int:
        return self._failed.get(user_id, 0)

    # --- login ---
    def authenticate(self, username: str, password: str) -> LoginResult:
        username = (username or "")[:MAX_USERNAME_LENGTH]
        user = self.find(username)
        if user is None:
            verify_password(_DUMMY_HASH, password)          # same work, same timing
            return LoginResult(False, UNKNOWN_USER)
        password_ok = verify_password(user.password_hash, password)
        with self._lock:
            user = self._users[user.user_id]
            if user.account_status == DISABLED:
                return LoginResult(False, ACCOUNT_DISABLED, user)
            if user.account_status == LOCKED:
                return LoginResult(False, ACCOUNT_LOCKED, user)
            if not password_ok:
                self._failed[user.user_id] += 1
                if self._failed[user.user_id] >= MAX_FAILED_ATTEMPTS:
                    user = replace(user, account_status=LOCKED)
                    self._users[user.user_id] = user
                    return LoginResult(False, BAD_PASSWORD, user, just_locked=True)
                return LoginResult(False, BAD_PASSWORD, user)
            self._failed[user.user_id] = 0
            return LoginResult(True, OK, user)

    # --- admin changes (the API checks permissions before calling these) ---
    def set_role(self, user_id: int, role: str) -> User:
        if role not in ROLES:
            raise ValueError(f"Unknown role {role!r}.")
        with self._lock:
            user = replace(self._users[user_id], role=role)
            self._users[user_id] = user
            return user

    def set_status(self, user_id: int, status: str) -> User:
        if status not in ACCOUNT_STATUSES:
            raise ValueError(f"Unknown account status {status!r}.")
        with self._lock:
            user = replace(self._users[user_id], account_status=status)
            self._users[user_id] = user
            if status == ACTIVE:
                self._failed[user_id] = 0                    # unlocking resets the counter
            return user


# ---------------------------------------------------------------------------
# 4. Sessions
# ---------------------------------------------------------------------------
@dataclass
class Session:
    user_id: int
    created_at: datetime
    expires_at: datetime


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SessionStore:
    """Random bearer tokens, stored only as SHA-256 digests.

    Why SHA-256 here but Argon2 for passwords? A token is 256 random bits, so
    nobody can guess it no matter how fast the hash is. Passwords are chosen by
    people and CAN be guessed, which is why they need a slow hash.

    `clock` is a function returning "now". Tests pass a fake clock so they can
    jump forward in time without waiting.
    """

    def __init__(self, idle_minutes: int = SESSION_IDLE_MINUTES, clock=datetime.now):
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}
        self.idle = timedelta(minutes=idle_minutes)
        self.clock = clock

    def create(self, user: User) -> tuple[str, Session]:
        token = secrets.token_urlsafe(32)                    # 256 bits of randomness
        now = self.clock()
        session = Session(user.user_id, now, now + self.idle)
        with self._lock:
            self._sessions[_token_digest(token)] = session
        return token, session

    def resolve(self, token: str) -> Session | None:
        """Return the live session for a token and extend it, or None if invalid/expired."""
        if not token or len(token) > 200:
            return None
        key = _token_digest(token)
        now = self.clock()
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            if now >= session.expires_at:
                del self._sessions[key]
                return None
            session.expires_at = now + self.idle             # sliding idle timeout
            return session

    def revoke(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(_token_digest(token or ""), None)

    def revoke_user(self, user_id: int) -> int:
        """End every session of one user, e.g. when an admin disables them."""
        with self._lock:
            keys = [k for k, s in self._sessions.items() if s.user_id == user_id]
            for k in keys:
                del self._sessions[k]
            return len(keys)
