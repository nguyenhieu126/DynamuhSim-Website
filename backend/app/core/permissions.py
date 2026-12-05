"""One server-side role policy, also returned by login/me for UI affordances."""
from enum import Enum

from app.db.models import Role


class Permission(str, Enum):
    VIEW_DATA = "view_data"
    OPERATE_ROBOT = "operate_robot"
    EDIT_SETTINGS = "edit_settings"
    MANAGE_USERS = "manage_users"
    EMERGENCY_STOP = "emergency_stop"


ROLE_PERMISSIONS = {
    Role.ADMIN: frozenset(Permission),
    Role.OPERATOR: frozenset({Permission.VIEW_DATA, Permission.OPERATE_ROBOT, Permission.EMERGENCY_STOP}),
    Role.VIEWER: frozenset({Permission.VIEW_DATA, Permission.EMERGENCY_STOP}),
}


def permissions_for(role: Role) -> list[Permission]:
    return sorted(ROLE_PERMISSIONS.get(role, ()), key=lambda permission: permission.value)


def permits(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, ())
