import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, ApiError, unwrap, type Schemas } from "@/api/client";
import { accountsQuery, keys, type Account } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { Dialog } from "@/components/ui/overlay";
import { useMe } from "@/lib/auth";
import { PLATFORMS, rulesFor, type PlatformName } from "@/lib/platforms";
import { notify, notifyError } from "@/lib/toast";

function ConnectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<"one" | "many" | "bluesky" | "oauth">("one");
  const [platform, setPlatform] = useState<PlatformName>("Facebook");
  const [accountId, setAccountId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [many, setMany] = useState("");
  const [bskyHandle, setBskyHandle] = useState("");
  const [bskyPassword, setBskyPassword] = useState("");
  const [instanceUrl, setInstanceUrl] = useState("https://mastodon.social");
  const [error, setError] = useState<ApiError>();
  const [skipped, setSkipped] = useState<Schemas["SkippedAccount"][]>([]);

  const done = () => {
    void queryClient.invalidateQueries({ queryKey: keys.accounts });
    void queryClient.invalidateQueries({ queryKey: keys.summary });
  };
  const connectOne = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/accounts", { body: { platform, account_id: accountId.trim(), display_name: displayName.trim() || null } })),
    onSuccess: () => {
      notify("Account connected.");
      done();
      setAccountId("");
      setDisplayName("");
      onOpenChange(false);
    },
    onError: (e) => (e instanceof ApiError ? setError(e) : notifyError(e)),
  });
  const connectMany = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/accounts/bulk", {
          body: { platform, account_ids: many.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean) },
        }),
      ),
    onSuccess: (result) => {
      done();
      setSkipped(result.skipped);
      notify(`${result.connected.length} connected${result.skipped.length ? `, ${result.skipped.length} skipped` : ""}.`);
      if (!result.skipped.length) {
        setMany("");
        onOpenChange(false);
      }
    },
    onError: (e) => (e instanceof ApiError ? setError(e) : notifyError(e)),
  });
  const connectBsky = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/accounts/bluesky", {
          body: { handle: bskyHandle.trim(), app_password: bskyPassword },
        }),
      ),
    onSuccess: () => {
      notify("Bluesky account connected.");
      done();
      setBskyHandle("");
      setBskyPassword("");
      onOpenChange(false);
    },
    onError: (e) => (e instanceof ApiError ? setError(e) : notifyError(e)),
  });
  const startMastodonOAuth = useMutation({
    mutationFn: () =>
      unwrap(
        api.GET("/api/v1/accounts/connect/{platform}", {
          params: { path: { platform: "Mastodon" }, query: { instance_url: instanceUrl.trim() || undefined } },
        }),
      ),
    onSuccess: (data) => {
      window.location.assign(data.authorize_url);
    },
    onError: (e) => (e instanceof ApiError ? setError(e) : notifyError(e)),
  });
  const busy = connectOne.isPending || connectMany.isPending || connectBsky.isPending || startMastodonOAuth.isPending;

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Connect an account" description="Connect a simulated account by identifier, or connect Mastodon / Bluesky.">
      <div role="tablist" aria-label="How to connect" className="mb-4 grid grid-cols-2 gap-1 rounded-lg bg-surface-2 p-1 text-xs sm:grid-cols-4">
        {(
          [
            ["one", "One account"],
            ["many", "Several at once"],
            ["oauth", "Mastodon OAuth"],
            ["bluesky", "Bluesky"],
          ] as const
        ).map(([m, label]) => (
          <button
            key={m}
            role="tab"
            type="button"
            aria-selected={mode === m}
            onClick={() => {
              setMode(m);
              setError(undefined);
              setSkipped([]);
            }}
            className={`rounded-md px-2 py-1.5 font-medium ${mode === m ? "bg-surface shadow-card" : "text-muted"}`}
          >
            {label}
          </button>
        ))}
      </div>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setError(undefined);
          setSkipped([]);
          if (mode === "one") connectOne.mutate();
          else if (mode === "many") connectMany.mutate();
          else if (mode === "bluesky") connectBsky.mutate();
          else startMastodonOAuth.mutate();
        }}
      >
        {(mode === "one" || mode === "many") && (
          <Field label="Platform">
            {(p) => (
              <Select {...p} value={platform} onChange={(e) => setPlatform(e.target.value as PlatformName)}>
                {PLATFORMS.map((n) => (
                  <option key={n} value={n}>
                    {rulesFor(n).name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        )}
        {mode === "one" ? (
          <>
            <Field label="Account identifier" hint="For example the page or handle name." error={error?.fieldMessage("account_id")}>
              {(p) => <Input {...p} value={accountId} onChange={(e) => setAccountId(e.target.value)} required />}
            </Field>
            <Field label="Display name (optional)" error={error?.fieldMessage("display_name")}>
              {(p) => <Input {...p} value={displayName} onChange={(e) => setDisplayName(e.target.value)} />}
            </Field>
          </>
        ) : mode === "many" ? (
          <Field label="Account identifiers" hint="Separate them with commas or new lines." error={error?.fieldMessage("account_ids")}>
            {(p) => <Textarea {...p} value={many} onChange={(e) => setMany(e.target.value)} required />}
          </Field>
        ) : mode === "bluesky" ? (
          <>
            <Field label="Bluesky handle" hint="For example alice.bsky.social">
              {(p) => <Input {...p} value={bskyHandle} onChange={(e) => setBskyHandle(e.target.value)} required />}
            </Field>
            <Field label="App Password" hint="Generated in Bluesky Settings → Privacy and security → App passwords.">
              {(p) => <Input {...p} type="password" value={bskyPassword} onChange={(e) => setBskyPassword(e.target.value)} required />}
            </Field>
          </>
        ) : (
          <Field label="Mastodon server URL" hint="For example https://mastodon.social">
            {(p) => <Input {...p} type="url" value={instanceUrl} onChange={(e) => setInstanceUrl(e.target.value)} required />}
          </Field>
        )}
        {error && !error.problem?.errors?.length && (
          <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">
            {error.message}
          </p>
        )}
        {skipped.length > 0 && (
          <div role="status" className="rounded-md bg-warning-soft px-3 py-2 text-sm text-warning">
            <p className="font-medium">Skipped:</p>
            <ul className="list-disc pl-5">
              {skipped.map((s) => (
                <li key={s.account_id}>
                  {s.account_id}: {s.reason}
                </li>
              ))}
            </ul>
          </div>
        )}
        <details className="text-xs text-muted">
          <summary className="cursor-pointer">Identifiers for trying out failures</summary>
          <p className="mt-2">
            Names starting with <code>fake-</code> behave in set ways: <code>fake-transient-2</code> fails twice then works, <code>fake-always-perm</code> is always rejected, <code>fake-slow-6</code> takes six seconds.
          </p>
        </details>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="submit"
            loading={busy}
            disabled={
              mode === "one"
                ? !accountId.trim()
                : mode === "many"
                  ? !many.trim()
                  : mode === "bluesky"
                    ? !bskyHandle.trim() || !bskyPassword
                    : !instanceUrl.trim()
            }
          >
            Connect
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function AccountRow({ account, canManage }: { account: Account; canManage: boolean }) {
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const disconnect = useMutation({
    mutationFn: () => unwrap(api.DELETE("/api/v1/accounts/{account_id}", { params: { path: { account_id: account.id } } })),
    onSuccess: () => {
      notify("Account disconnected.");
      setConfirming(false);
      void queryClient.invalidateQueries({ queryKey: keys.accounts });
      void queryClient.invalidateQueries({ queryKey: keys.summary });
    },
    onError: (e) => notifyError(e),
  });
  return (
    <li className="flex items-center justify-between gap-3 py-3">
      <div className="min-w-0">
        <p className="truncate font-medium">{account.display_name || account.account_id}</p>
        <p className="truncate text-xs text-muted">
          {account.display_name ? `${account.account_id} · ` : ""}Connected {new Date(account.created_at).toLocaleDateString()}
        </p>
        {account.status === "needs_reauth" && (
          <p role="alert" className="mt-1 text-xs text-danger">
            Reconnect required{account.needs_reauth_reason ? `: ${account.needs_reauth_reason}` : "."}
          </p>
        )}
      </div>
      <div className="flex items-center gap-2">
        {account.status === "needs_reauth" && <Badge tone="danger">Needs reconnect</Badge>}
        <Badge tone="primary">{rulesFor(account.platform).name}</Badge>
      </div>
      {canManage && (
        <>
          <Button variant="ghost" size="icon" aria-label={`Disconnect ${account.display_name || account.account_id}`} onClick={() => setConfirming(true)}>
            <Trash2 aria-hidden />
          </Button>
          <Dialog
            open={confirming}
            onOpenChange={setConfirming}
            title="Disconnect this account?"
            description="Posts already published stay where they are. Drafts and scheduled posts aimed at this account will lose it as a target. You can connect it again later."
            footer={
              <>
                <Button variant="ghost" onClick={() => setConfirming(false)}>
                  Keep it
                </Button>
                <Button variant="danger" loading={disconnect.isPending} onClick={() => disconnect.mutate()}>
                  Disconnect
                </Button>
              </>
            }
          />
        </>
      )}
    </li>
  );
}

export function AccountsPage() {
  const me = useMe();
  const accounts = useQuery(accountsQuery);
  const [open, setOpen] = useState(false);
  const canManage = me.can("manage_accounts");
  const connectButton = canManage && (
    <Button onClick={() => setOpen(true)}>
      <Plus aria-hidden /> Connect an account
    </Button>
  );
  return (
    <>
      <PageHeader title="Accounts" description="The social accounts your posts can be sent to." actions={connectButton} />
      {accounts.isPending ? (
        <Card className="grid gap-3 p-5">
          <Skeleton className="h-10" />
          <Skeleton className="h-10" />
        </Card>
      ) : accounts.isError ? (
        <ErrorState message={accounts.error.message} onRetry={() => void accounts.refetch()} />
      ) : accounts.data.items.length === 0 ? (
        <EmptyState title="No accounts yet" icon={<Plug className="size-8" />} action={connectButton || undefined}>
          {canManage ? "Connect an account so you can publish to it." : "Ask an Admin or Creator to connect one."}
        </EmptyState>
      ) : (
        <Card className="px-5">
          <ul className="divide-y divide-line">
            {accounts.data.items.map((a) => (
              <AccountRow key={a.id} account={a} canManage={canManage} />
            ))}
          </ul>
        </Card>
      )}
      <ConnectDialog open={open} onOpenChange={setOpen} />
    </>
  );
}
