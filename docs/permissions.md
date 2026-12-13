# Permissions

Roles are held **per workspace**: the same person can be an Admin in their own workspace
and a Client in someone else's. Every request is checked against the caller's role in the
workspace they are currently working in, read from the database each time, so a demotion
or removal takes effect immediately.

The table below is generated from `ROLE_PERMISSIONS` in
`backend/app/core/permissions.py`, which is the single source of truth. A test renders
that table and fails if this document differs, so the two cannot drift apart. Routes ask
for a permission, never for a role name.

<!-- table:start -->
| Action | Admin | Creator | Analyst | Client |
|---|---|---|---|---|
| View accounts, drafts, scheduled and published posts | yes | yes | yes | yes |
| Create, edit, delete, schedule, publish and retry posts | yes | yes | no | no |
| Connect or disconnect social accounts | yes | yes | no | no |
| View and export analytics | yes | yes | yes | no |
| Manage members, roles and invitations | yes | no | no | no |
<!-- table:end -->

## Rules that apply on top of the table

- **Only an Admin changes roles**, and nobody can change their own role.
- **The last Admin of a workspace cannot be demoted or removed**, so a workspace is never
  left without one.
- **An invitation works once, for 7 days, and only for the address it was sent to.** The
  invited person must be logged in as that address to accept it.
- **Signing up creates a personal workspace** in which you are the Admin. That gives you
  nothing in anyone else's workspace.
- **Another workspace's data does not exist as far as you are concerned**: asking for it
  gives the same "not found" as an id that was never used. This is enforced in the
  repository layer, not by each route.

## Changing the table

Edit `ROLE_PERMISSIONS` (and `ACTION_LABELS` for a new permission) in
`backend/app/core/permissions.py`, then regenerate the table:

```powershell
uv run python -c "from backend.app.core.permissions import render_table; print(render_table())"
```

and paste the output between the markers above. `tests/api/test_permission_matrix.py`
checks every endpoint against every role, so a route that asks for the wrong permission
fails there.
