import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { api, setCsrfToken, unwrap } from "@/api/client";
import { keys } from "@/api/queries";
import { Button, buttonStyles } from "@/components/ui/button";
import { Card, EmptyState } from "@/components/ui/feedback";
import { useMe } from "@/lib/auth";
import { notify, notifyError } from "@/lib/toast";

/** Where the link in an invitation email lands. */
export function InvitePage() {
  const { token } = useSearch({ from: "/app/accept-invitation" });
  const me = useMe();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const accept = useMutation({
    mutationFn: async () => {
      const joined = await unwrap(api.POST("/api/v1/invitations/accept", { body: { token: token ?? "" } }));
      // Accepting adds you to the workspace; switching makes it the one you are working in.
      const session = await unwrap(api.PUT("/api/v1/auth/workspace", { body: { workspace_id: joined.id } }));
      return session;
    },
    onSuccess: async (session) => {
      setCsrfToken(session.csrf_token);
      queryClient.clear();
      queryClient.setQueryData(keys.session, session);
      notify(`You joined ${session.workspace.name}.`);
      await navigate({ to: "/" });
    },
    onError: (e) => notifyError(e),
  });

  if (!token)
    return (
      <EmptyState
        title="This invitation link is incomplete"
        action={
          <Link to="/" className={buttonStyles()}>
            Go to the dashboard
          </Link>
        }
      >
        Open the link from the invitation email again.
      </EmptyState>
    );
  return (
    <Card className="mx-auto max-w-md p-6 text-center">
      <h1 className="text-xl font-semibold">Join a workspace</h1>
      <p className="mb-5 mt-2 text-sm text-muted">
        You are logged in as <strong className="text-text">{me.user.email}</strong>. The invitation is for that address.
      </p>
      <Button loading={accept.isPending} onClick={() => accept.mutate()}>
        Accept the invitation
      </Button>
    </Card>
  );
}
