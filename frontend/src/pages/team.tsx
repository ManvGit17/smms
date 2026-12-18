import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MailPlus, UserMinus } from "lucide-react";
import { useState } from "react";
import { api, ApiError, unwrap } from "@/api/client";
import { invitationsQuery, keys, membersQuery } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { Field, Input, Select } from "@/components/ui/form";
import { Dialog } from "@/components/ui/overlay";
import { ROLES, useMe, type Role } from "@/lib/auth";
import { formatDate } from "@/lib/format";
import { notify, notifyError } from "@/lib/toast";

const ROLE_HELP: Record<string, string> = {
  Admin: "Everything, including people and roles.",
  Creator: "Write, schedule and publish posts; connect accounts; see analytics.",
  Analyst: "See posts, accounts and analytics.",
  Client: "See accounts and posts.",
};

function InviteForm() {
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("Creator");
  const [error, setError] = useState<ApiError>();
  const invite = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/workspaces/current/invitations", { body: { email: email.trim(), role } })),
    onSuccess: () => {
      notify(`Invitation sent to ${email.trim()}.`);
      setEmail("");
      void queryClient.invalidateQueries({ queryKey: keys.invitations });
    },
    onError: (e) => (e instanceof ApiError ? setError(e) : notifyError(e)),
  });
  return (
    <Card className="p-5">
      <h2 className="text-base font-semibold">Invite someone</h2>
      <p className="mb-4 mt-1 text-sm text-muted">They get an email with a link that works for a limited time.</p>
      <form
        className="grid items-start gap-3 sm:grid-cols-[1fr_12rem_auto]"
        onSubmit={(e) => {
          e.preventDefault();
          setError(undefined);
          invite.mutate();
        }}
      >
        <Field label="Email" error={error?.fieldMessage("email") ?? (error && !error.problem?.errors?.length ? error.message : undefined)}>
          {(p) => <Input {...p} type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
        <Field label="Role" hint={ROLE_HELP[role]}>
          {(p) => (
            <Select {...p} value={role} onChange={(e) => setRole(e.target.value as Role)}>
              {ROLES.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </Select>
          )}
        </Field>
        <Button type="submit" className="sm:mt-[1.65rem]" loading={invite.isPending} disabled={!email.trim()}>
          <MailPlus aria-hidden /> Send invitation
        </Button>
      </form>
    </Card>
  );
}

export function TeamPage() {
  const me = useMe();
  const queryClient = useQueryClient();
  const members = useQuery(membersQuery);
  const invitations = useQuery(invitationsQuery);
  const [removing, setRemoving] = useState<{ id: string; name: string } | null>(null);

  const changeRole = useMutation({
    mutationFn: ({ id, role }: { id: string; role: Role }) => unwrap(api.PATCH("/api/v1/workspaces/current/members/{user_id}", { params: { path: { user_id: id } }, body: { role } })),
    onSuccess: () => {
      notify("Role updated.");
      void queryClient.invalidateQueries({ queryKey: keys.members });
    },
    onError: (e) => {
      notifyError(e);
      void queryClient.invalidateQueries({ queryKey: keys.members });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/workspaces/current/members/{user_id}", { params: { path: { user_id: id } } })),
    onSuccess: () => {
      notify("Member removed.");
      setRemoving(null);
      void queryClient.invalidateQueries({ queryKey: keys.members });
    },
    onError: (e) => notifyError(e),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE("/api/v1/workspaces/current/invitations/{invitation_id}", { params: { path: { invitation_id: id } } })),
    onSuccess: () => {
      notify("Invitation cancelled.");
      void queryClient.invalidateQueries({ queryKey: keys.invitations });
    },
    onError: (e) => notifyError(e),
  });

  return (
    <>
      <PageHeader title="Team" description="Who can use this workspace, and what each person may do." />
      <div className="grid gap-6">
        <InviteForm />

        <Card className="p-5">
          <h2 className="mb-3 text-base font-semibold">Members</h2>
          {members.isPending ? (
            <Skeleton className="h-24" />
          ) : members.isError ? (
            <ErrorState message={members.error.message} onRetry={() => void members.refetch()} />
          ) : (
            <ul className="divide-y divide-line">
              {members.data.items.map((m) => {
                const mine = m.user_id === me.user.id;
                return (
                  <li key={m.user_id} className="flex flex-wrap items-center gap-3 py-3">
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium">
                        {m.name} {mine && <span className="text-xs font-normal text-muted">(you)</span>}
                      </p>
                      <p className="truncate text-xs text-muted">
                        {m.email} · joined {formatDate(m.joined_at, me.zone)}
                      </p>
                    </div>
                    <label className="sr-only" htmlFor={`role-${m.user_id}`}>
                      Role for {m.name}
                    </label>
                    <Select id={`role-${m.user_id}`} className="w-36" value={m.role} disabled={changeRole.isPending} onChange={(e) => changeRole.mutate({ id: m.user_id, role: e.target.value as Role })}>
                      {ROLES.map((r) => (
                        <option key={r}>{r}</option>
                      ))}
                    </Select>
                    <Button variant="ghost" size="icon" aria-label={`Remove ${m.name}`} onClick={() => setRemoving({ id: m.user_id, name: m.name })}>
                      <UserMinus aria-hidden />
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <Card className="p-5">
          <h2 className="mb-3 text-base font-semibold">Waiting to accept</h2>
          {invitations.isPending ? (
            <Skeleton className="h-12" />
          ) : invitations.isError ? (
            <ErrorState message={invitations.error.message} onRetry={() => void invitations.refetch()} />
          ) : invitations.data.items.length === 0 ? (
            <EmptyState title="No open invitations">People you invite will be listed here until they accept.</EmptyState>
          ) : (
            <ul className="divide-y divide-line">
              {invitations.data.items.map((i) => (
                <li key={i.id} className="flex items-center gap-3 py-3">
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium">{i.email}</p>
                    <p className="text-xs text-muted">
                      {i.role} · expires {formatDate(i.expires_at, me.zone)}
                    </p>
                  </div>
                  <Button variant="secondary" size="sm" loading={revoke.isPending && revoke.variables === i.id} onClick={() => revoke.mutate(i.id)}>
                    Cancel invitation
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <Dialog
        open={!!removing}
        onOpenChange={(o) => !o && setRemoving(null)}
        title={`Remove ${removing?.name ?? "this person"}?`}
        description="They lose access to this workspace straight away. You can invite them again later."
        footer={
          <>
            <Button variant="ghost" onClick={() => setRemoving(null)}>
              Keep them
            </Button>
            <Button variant="danger" loading={remove.isPending} onClick={() => removing && remove.mutate(removing.id)}>
              Remove
            </Button>
          </>
        }
      />
    </>
  );
}
