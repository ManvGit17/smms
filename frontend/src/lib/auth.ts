import { useSuspenseQuery } from "@tanstack/react-query";
import { sessionQuery } from "@/api/queries";
import { browserZone } from "@/lib/format";

// Mirrors backend/app/core/permissions.py (the server decides; this only hides what would be refused).
export type Permission = "view_workspace" | "edit_posts" | "manage_accounts" | "view_analytics" | "manage_members";

const ROLE_PERMISSIONS: Record<string, readonly Permission[]> = {
  Admin: ["view_workspace", "edit_posts", "manage_accounts", "view_analytics", "manage_members"],
  Creator: ["view_workspace", "edit_posts", "manage_accounts", "view_analytics"],
  Analyst: ["view_workspace", "view_analytics"],
  Client: ["view_workspace"],
};

export const ROLES = ["Admin", "Creator", "Analyst", "Client"] as const;
export type Role = (typeof ROLES)[number];

export function can(role: string, permission: Permission): boolean {
  return ROLE_PERMISSIONS[role]?.includes(permission) ?? false;
}

/** The logged-in person. Only used below routes that already required a session. */
export function useMe() {
  const { data } = useSuspenseQuery(sessionQuery);
  if (!data) throw new Error("not logged in");
  return {
    user: data.user,
    workspace: data.workspace,
    zone: data.user.timezone || browserZone(),
    can: (p: Permission) => can(data.workspace.role, p),
  };
}
