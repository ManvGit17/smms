"""Who may do what: the one permission table.

`ROLE_PERMISSIONS` is the single source of truth. Routes ask for a permission, never for
a role name. `docs/permissions.md` contains the same table; a test renders this one and
fails if the document differs, so the two cannot drift apart.
"""

from __future__ import annotations

from enum import StrEnum


class Permission(StrEnum):
    VIEW_WORKSPACE = "view_workspace"  # accounts, drafts, scheduled and published posts
    EDIT_POSTS = "edit_posts"  # create, edit, delete, schedule, publish, retry
    MANAGE_ACCOUNTS = "manage_accounts"  # connect and disconnect social accounts
    VIEW_ANALYTICS = "view_analytics"  # view and export analytics
    MANAGE_MEMBERS = "manage_members"  # members, roles and invitations


ALL_ROLES = ("Admin", "Creator", "Analyst", "Client")

ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "Admin": frozenset(Permission),
    "Creator": frozenset(
        {
            Permission.VIEW_WORKSPACE,
            Permission.EDIT_POSTS,
            Permission.MANAGE_ACCOUNTS,
            Permission.VIEW_ANALYTICS,
        }
    ),
    "Analyst": frozenset({Permission.VIEW_WORKSPACE, Permission.VIEW_ANALYTICS}),
    "Client": frozenset({Permission.VIEW_WORKSPACE}),
}

ACTION_LABELS: dict[Permission, str] = {
    Permission.VIEW_WORKSPACE: "View accounts, drafts, scheduled and published posts",
    Permission.EDIT_POSTS: "Create, edit, delete, schedule, publish and retry posts",
    Permission.MANAGE_ACCOUNTS: "Connect or disconnect social accounts",
    Permission.VIEW_ANALYTICS: "View and export analytics",
    Permission.MANAGE_MEMBERS: "Manage members, roles and invitations",
}


def has_permission(role: str, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def render_table() -> str:
    """The table as Markdown, in the form used in docs/permissions.md."""
    lines = [
        "| Action | " + " | ".join(ALL_ROLES) + " |",
        "|---|" + "---|" * len(ALL_ROLES),
    ]
    for permission in Permission:
        cells = ["yes" if has_permission(role, permission) else "no" for role in ALL_ROLES]
        lines.append(f"| {ACTION_LABELS[permission]} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
