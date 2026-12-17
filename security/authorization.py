"""Module D: what may you do? Role-based access control (RBAC).

RBAC in one sentence: permissions are given to ROLES, and each user has one
role. To find out if a user may do something, look up their role's
permissions. Changing what supervisors can do is one edit in ROLE_PERMISSIONS
below instead of an edit per person.

Three principles shape the table:

- LEAST PRIVILEGE. Each role gets only what its job needs. The administrator
  manages users and settings but does NOT get patient accounts, because
  running the system is not the same job as working patient balances.
- DENY BY DEFAULT. A permission that is not listed is refused. An unknown
  role has no permissions at all.
- ENFORCED ON THE BACKEND. The API calls `require_permission` before it does
  anything (see backend/main.py). Hiding a button in the user interface is a
  convenience, not a control: anyone can send the request without the button.

Roles and permissions follow the project brief (Module D, section 1).
"""

EMPLOYEE = "employee"
SUPERVISOR = "supervisor"
ADMIN = "admin"
ROLES = (EMPLOYEE, SUPERVISOR, ADMIN)

# --- Permissions: "area:action" names, one per thing the API can do. ---
VIEW_ACCOUNTS = "accounts:view"              # open permitted patient financial accounts
UPDATE_ACCOUNT_STATUS = "accounts:update"    # mark under review, resolve, dismiss
VIEW_DASHBOARD = "dashboard:view"            # departmental KPIs
EXPORT_REPORTS = "reports:export"            # operational reports: download accounts as CSV
VIEW_EMPLOYEE_ACTIVITY = "activity:view"     # who opened / changed which account
VIEW_AUDIT_LOG = "audit:view"                # the full security audit log
VIEW_SECURITY_ALERTS = "alerts:view"         # suspicious-activity alerts
MANAGE_USERS = "users:manage"                # list users, disable, unlock
MANAGE_ROLES = "roles:manage"                # change a user's role
MANAGE_SETTINGS = "settings:manage"          # alert thresholds and other settings

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    EMPLOYEE: frozenset({
        VIEW_ACCOUNTS,
        UPDATE_ACCOUNT_STATUS,
    }),
    SUPERVISOR: frozenset({
        VIEW_ACCOUNTS,
        UPDATE_ACCOUNT_STATUS,
        VIEW_DASHBOARD,
        EXPORT_REPORTS,
        VIEW_EMPLOYEE_ACTIVITY,
    }),
    ADMIN: frozenset({
        VIEW_AUDIT_LOG,
        VIEW_SECURITY_ALERTS,
        MANAGE_USERS,
        MANAGE_ROLES,
        MANAGE_SETTINGS,
    }),
}

ALL_PERMISSIONS = frozenset().union(*ROLE_PERMISSIONS.values())


class PermissionDenied(Exception):
    """Raised when a role lacks a permission. The API turns it into HTTP 403."""

    def __init__(self, role: str, permission: str):
        self.role = role
        self.permission = permission
        super().__init__(f"Role {role!r} does not have permission {permission!r}.")


def permissions_for(role: str) -> frozenset[str]:
    """Every permission a role has. Unknown roles get none (deny by default)."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def has_permission(role: str, permission: str) -> bool:
    return permission in permissions_for(role)


def require_permission(role: str, permission: str) -> None:
    """Do nothing if allowed, raise PermissionDenied otherwise."""
    if not has_permission(role, permission):
        raise PermissionDenied(role, permission)


def permission_matrix() -> list[dict]:
    """One row per permission with a yes/no per role. Used by the docs and the API."""
    return [
        {"permission": p, **{role: has_permission(role, p) for role in ROLES}}
        for p in sorted(ALL_PERMISSIONS)
    ]
