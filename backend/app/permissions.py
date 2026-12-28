from __future__ import annotations

from enum import Enum
from typing import Iterable

from fastapi import HTTPException

from .security import audit_log


class Permission(str, Enum):
    READ_FILES = "READ_FILES"
    WRITE_PROJECT_FILES = "WRITE_PROJECT_FILES"
    EXECUTE_COMMANDS = "EXECUTE_COMMANDS"
    BROWSER_NAVIGATION = "BROWSER_NAVIGATION"
    BROWSER_INTERACTION = "BROWSER_INTERACTION"
    NETWORK_ACCESS = "NETWORK_ACCESS"
    INSTALL_DEPENDENCIES = "INSTALL_DEPENDENCIES"
    ACCESS_CONNECTED_INTEGRATIONS = "ACCESS_CONNECTED_INTEGRATIONS"
    DEPLOY_APPLICATION = "DEPLOY_APPLICATION"


class ActionCategory(str, Enum):
    ROUTINE = "A_ROUTINE"          # Autonomous, no approval needed
    SCOPED = "B_SCOPED"            # Autonomous when scoped permission granted
    CONSEQUENTIAL = "C_CONSEQUENTIAL"  # Requires explicit user approval


MODE_DEFAULT_PERMISSIONS: dict[str, set[Permission]] = {
    "chat": {Permission.READ_FILES},
    "research": {Permission.READ_FILES, Permission.WRITE_PROJECT_FILES, Permission.BROWSER_NAVIGATION, Permission.NETWORK_ACCESS},
    "agent": {
        Permission.READ_FILES,
        Permission.WRITE_PROJECT_FILES,
        Permission.EXECUTE_COMMANDS,
        Permission.BROWSER_NAVIGATION,
        Permission.BROWSER_INTERACTION,
        Permission.NETWORK_ACCESS,
        Permission.INSTALL_DEPENDENCIES,
    },
    "build": {
        Permission.READ_FILES,
        Permission.WRITE_PROJECT_FILES,
        Permission.EXECUTE_COMMANDS,
        Permission.INSTALL_DEPENDENCIES,
    },
    "fullstack": {
        Permission.READ_FILES,
        Permission.WRITE_PROJECT_FILES,
        Permission.EXECUTE_COMMANDS,
        Permission.INSTALL_DEPENDENCIES,
        Permission.BROWSER_NAVIGATION,
    },
}


class TaskPermissionContext:
    """Scoped, temporary least-privilege permission manager for a single task."""

    def __init__(self, user_id: str, project_id: str, task_id: str, mode: str, extra: Iterable[Permission] = ()):
        self.user_id = user_id
        self.project_id = project_id
        self.task_id = task_id
        self.mode = mode
        self._granted: set[Permission] = set(MODE_DEFAULT_PERMISSIONS.get(mode, {Permission.READ_FILES}))
        self._granted.update(extra)
        self._revoked = False
        audit_log(
            user_id,
            "permission.grant",
            "task",
            task_id,
            details={"project_id": project_id, "mode": mode, "permissions": sorted(p.value for p in self._granted)},
        )

    def has(self, perm: Permission) -> bool:
        return (not self._revoked) and (perm in self._granted)

    def require(self, perm: Permission, category: ActionCategory = ActionCategory.ROUTINE, approved: bool = False) -> None:
        if self._revoked:
            audit_log(self.user_id, "permission.denied_revoked", "task", self.task_id, details={"permission": perm.value})
            raise HTTPException(status_code=403, detail=f"Task permissions have been revoked ({perm.value})")

        if perm not in self._granted:
            audit_log(self.user_id, "permission.denied", "task", self.task_id, details={"permission": perm.value, "mode": self.mode})
            raise HTTPException(status_code=403, detail=f"Permission {perm.value} not granted for mode '{self.mode}'")

        if category == ActionCategory.CONSEQUENTIAL and not approved:
            audit_log(self.user_id, "permission.approval_required", "task", self.task_id, details={"permission": perm.value})
            raise HTTPException(status_code=409, detail=f"Explicit user approval required for consequential action ({perm.value})")

    def revoke_all(self) -> None:
        if not self._revoked:
            self._revoked = True
            self._granted.clear()
            audit_log(self.user_id, "permission.revoke_all", "task", self.task_id, details={"project_id": self.project_id})
