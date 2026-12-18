import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useBlocker, useNavigate, useSearch } from "@tanstack/react-router";
import { AlertCircle, CalendarClock, CheckCircle2, ImagePlus, Loader2, Send, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, unwrap, type Schemas } from "@/api/client";
import { accountsQuery, keys, postQuery, transcriptionConfigQuery, type Post } from "@/api/queries";
import { uploadMedia } from "@/api/upload";
import { VoiceRecorder } from "@/components/voice-recorder";
import { Button } from "@/components/ui/button";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Skeleton } from "@/components/ui/feedback";
import { Field, Input, Textarea } from "@/components/ui/form";
import { Dialog } from "@/components/ui/overlay";
import { useMe } from "@/lib/auth";
import { formatBytes, instantToZoned, zonedToInstant } from "@/lib/format";
import { checkPost, rulesFor } from "@/lib/platforms";
import { notify, notifyError } from "@/lib/toast";
import { cn } from "@/lib/utils";

const AUTOSAVE_MS = 1500;

type SaveState = "idle" | "saving" | "saved" | "failed";

function defaultLocalTime(zone: string): string {
  return instantToZoned(new Date(Date.now() + 60 * 60_000).toISOString(), zone);
}

/** Loads the post being edited (if any), then hands it to the composer. The composer is only
 *  remounted when the person asks for a different post, not when it creates its own draft. */
export function ComposePage() {
  const me = useMe();
  const { draft } = useSearch({ from: "/app/compose" });
  const [seen, setSeen] = useState(draft);
  const [epoch, setEpoch] = useState(0);
  const [owned, setOwned] = useState<string>();
  if (draft !== seen) {
    setSeen(draft);
    if (draft !== owned) {
      setEpoch((e) => e + 1);
      setOwned(undefined);
    }
  }
  const existing = useQuery({ ...postQuery(draft ?? ""), enabled: !!draft });

  if (!me.can("edit_posts"))
    return <EmptyState title="Your role cannot write posts">Ask an Admin to change your role if you need to.</EmptyState>;
  if (draft && existing.isPending) return <Skeleton className="h-96" />;
  if (draft && existing.isError) return <ErrorState message={existing.error.message} onRetry={() => void existing.refetch()} />;
  return <Composer key={epoch} initial={draft ? existing.data : undefined} onCreated={setOwned} />;
}

function Composer({ initial, onCreated }: { initial: Post | undefined; onCreated: (id: string) => void }) {
  const me = useMe();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const accounts = useQuery(accountsQuery);

  const [postId, setPostId] = useState<string | undefined>(initial?.id);
  const [title, setTitle] = useState(initial?.title ?? "");
  const [content, setContent] = useState(initial?.content ?? "");
  const [selected, setSelected] = useState<string[]>(() => initial?.targets.map((t) => t.social_account_id) ?? []);
  const [media, setMedia] = useState<Post["media"]>(initial?.media ?? []);
  const [saveState, setSaveState] = useState<SaveState>(initial ? "saved" : "idle");
  const [unsaved, setUnsaved] = useState(false);
  const [savedAt, setSavedAt] = useState<Date>();
  const [uploads, setUploads] = useState<{ name: string; progress: number }[]>([]);
  const [uploadError, setUploadError] = useState<string>();
  const [dragging, setDragging] = useState(false);
  const [when, setWhen] = useState(() => (initial?.scheduled_at ? instantToZoned(initial.scheduled_at, me.zone) : defaultLocalTime(me.zone)));
  const [whenError, setWhenError] = useState<string>();
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [status, setStatus] = useState<Post["status"]>(initial?.status ?? "draft");
  const [aiGenerated, setAiGenerated] = useState(false);
  const [variants, setVariants] = useState<Schemas["PlatformVariantOut"][]>([]);
  const transcriptionConfig = useQuery(transcriptionConfigQuery);

  // Edits since the last successful save. A ref, so the autosave timer always sees the latest.
  const version = useRef(0);
  const savedVersion = useRef(0);
  const saving = useRef<Promise<string | undefined> | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const latest = useRef({ title, content, selected, postId });

  const editable = status === "draft" || status === "scheduled";

  const doSave = useCallback(async (): Promise<string | undefined> => {
    if (saving.current) await saving.current;
    const sentVersion = version.current;
    if (sentVersion === savedVersion.current && latest.current.postId) return latest.current.postId;
    const { title: t, content: c, selected: s, postId: id } = latest.current;
    setSaveState("saving");
    const run = (async () => {
      try {
        let saved: Post;
        if (id) {
          saved = await unwrap(api.PATCH("/api/v1/posts/{post_id}", { params: { path: { post_id: id } }, body: { title: t, content: c, account_ids: s } }));
        } else {
          saved = await unwrap(api.POST("/api/v1/posts", { body: { title: t, content: c, account_ids: s } }));
          setPostId(saved.id);
          latest.current.postId = saved.id;
          onCreated(saved.id);
        }
        savedVersion.current = sentVersion;
        if (!id) void navigate({ to: "/compose", search: { draft: saved.id }, replace: true });
        if (version.current === sentVersion) setUnsaved(false);
        setSavedAt(new Date());
        setSaveState("saved");
        queryClient.setQueryData(keys.post(saved.id), saved);
        void queryClient.invalidateQueries({ queryKey: keys.posts });
        void queryClient.invalidateQueries({ queryKey: keys.summary });
        return saved.id;
      } catch (e) {
        setSaveState("failed");
        if (e instanceof ApiError && e.status === 409) setStatus("published"); // no longer editable
        notifyError(e, "We could not save your changes.");
        return undefined;
      }
    })();
    saving.current = run;
    const result = await run;
    saving.current = null;
    return result;
  }, [navigate, onCreated, queryClient]);

  const touch = useCallback(() => {
    version.current += 1;
    setUnsaved(true);
    setSaveState((s) => (s === "saving" ? s : "idle"));
    clearTimeout(timer.current);
    timer.current = setTimeout(() => void doSave(), AUTOSAVE_MS);
  }, [doSave]);

  useEffect(() => () => clearTimeout(timer.current), []);

  // Ask before leaving with changes that are not saved yet.
  const blocker = useBlocker({
    // Only leaving this page matters; the composer's own `?draft=` update stays on it.
    shouldBlockFn: ({ current, next }) =>
      current.pathname !== next.pathname && (version.current !== savedVersion.current || saveState === "failed"),
    enableBeforeUnload: () => version.current !== savedVersion.current || saveState === "failed",
    withResolver: true,
  });

  // Ctrl/Cmd+S saves now.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        clearTimeout(timer.current);
        void doSave().then((id) => id && notify("Draft saved."));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doSave]);

  const accountsById = useMemo(() => new Map((accounts.data?.items ?? []).map((a) => [a.id, a])), [accounts.data]);
  const platforms = useMemo(() => [...new Set(selected.map((id) => accountsById.get(id)?.platform).filter((p): p is NonNullable<typeof p> => !!p))], [selected, accountsById]);
  const problems = platforms.flatMap((p) => checkPost(p, content, media.length).map((x) => ({ platform: p, ...x })));
  const blocking = problems.filter((p) => p.level === "error");
  const emptyPost = !content.trim() && media.length === 0;
  const cannotSend = !editable || emptyPost || selected.length === 0 || blocking.length > 0;
  const reason = !editable
    ? "This post can no longer be edited."
    : selected.length === 0
      ? "Choose at least one account."
      : emptyPost
        ? "Write something or add a file."
        : blocking.length > 0
          ? "Fix the problems shown in the previews."
          : undefined;

  const addFiles = async (list: FileList | File[]) => {
    const files = [...list];
    if (!files.length) return;
    setUploadError(undefined);
    const id = await doSave();
    if (!id) return;
    setUploads(files.map((f) => ({ name: f.name, progress: 0 })));
    try {
      const updated = await uploadMedia(id, files, (fraction) => setUploads((u) => u.map((x) => ({ ...x, progress: fraction }))));
      setMedia(updated.media);
      queryClient.setQueryData(keys.post(id), updated);
    } catch (e) {
      setUploadError(e instanceof ApiError ? e.message : "The upload failed.");
    } finally {
      setUploads([]);
    }
  };

  const removeMedia = useMutation({
    mutationFn: (mediaId: string) => unwrap(api.DELETE("/api/v1/posts/{post_id}/media/{media_id}", { params: { path: { post_id: postId ?? "", media_id: mediaId } } })),
    onSuccess: (_d, mediaId) => setMedia((m) => m.filter((x) => x.id !== mediaId)),
    onError: (e) => notifyError(e),
  });

  const adapt = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/composer/adapt", {
          body: { transcript: content, platforms, media_count: media.length },
        }),
      ),
    onSuccess: (data) => {
      setVariants(data.variants);
      notify("Draft variants generated. Review before saving or publishing.");
    },
    onError: (e) => notifyError(e, "Could not adapt draft."),
  });

  const publish = useMutation({
    mutationFn: async () => {
      clearTimeout(timer.current);
      const id = await doSave();
      if (!id) throw new Error("save failed");
      return unwrap(api.POST("/api/v1/posts/{post_id}/publish", { params: { path: { post_id: id } } }));
    },
    onSuccess: (p) => {
      savedVersion.current = version.current;
      notify("Sending your post now.");
      void queryClient.invalidateQueries({ queryKey: keys.posts });
      void navigate({ to: "/posts/$postId", params: { postId: p.id } });
    },
    onError: (e) => e instanceof ApiError && notifyError(e),
  });

  const schedule = useMutation({
    mutationFn: async () => {
      clearTimeout(timer.current);
      const id = await doSave();
      if (!id) throw new Error("save failed");
      return unwrap(api.POST("/api/v1/posts/{post_id}/schedule", { params: { path: { post_id: id } }, body: { scheduled_at: zonedToInstant(when, me.zone) } }));
    },
    onSuccess: (p) => {
      savedVersion.current = version.current;
      setScheduleOpen(false);
      notify("Scheduled.");
      void queryClient.invalidateQueries({ queryKey: keys.posts });
      void queryClient.invalidateQueries({ queryKey: keys.summary });
      void navigate({ to: "/posts/$postId", params: { postId: p.id } });
    },
    onError: (e) => {
      if (e instanceof ApiError) setWhenError(e.fieldMessage("scheduled_at") ?? e.message);
    },
  });

  const statusText =
    saveState === "saving" ? (
      <span className="flex items-center gap-1">
        <Loader2 className="size-3.5 animate-spin" aria-hidden /> Saving…
      </span>
    ) : saveState === "failed" ? (
      <span className="flex items-center gap-1 text-danger">
        <AlertCircle className="size-3.5" aria-hidden /> Not saved
      </span>
    ) : unsaved ? (
      "Unsaved changes"
    ) : savedAt ? (
      <span className="flex items-center gap-1">
        <CheckCircle2 className="size-3.5 text-success" aria-hidden /> Saved {savedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
      </span>
    ) : postId ? (
      "Saved"
    ) : (
      "Not saved yet"
    );

  return (
    <>
      <PageHeader
        title={postId ? "Edit post" : "New post"}
        description="Write once, choose where it goes, and check each platform's preview."
        actions={
          <span className="text-sm text-muted" role="status" aria-live="polite">
            {statusText}
          </span>
        }
      />

      {!editable && (
        <p role="alert" className="mb-4 rounded-md bg-warning-soft px-3 py-2 text-sm text-warning">
          This post has been sent or is being sent, so it can no longer be edited.
        </p>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <div className="grid content-start gap-6">
          <Card className="grid gap-5 p-5">
            <fieldset className="grid gap-2" disabled={!editable}>
              <legend className="mb-1 text-sm font-medium">Post to</legend>
              {accounts.isPending ? (
                <Skeleton className="h-10" />
              ) : accounts.data?.items.length === 0 ? (
                <p className="text-sm text-muted">No accounts connected yet. Connect one on the Accounts page.</p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {accounts.data?.items.map((a) => {
                    const on = selected.includes(a.id);
                    return (
                      <label
                        key={a.id}
                        className={cn(
                          "flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1.5 text-sm transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-ring",
                          on ? "border-primary bg-primary-soft text-primary" : "border-line hover:bg-surface-2",
                        )}
                      >
                        <input
                          type="checkbox"
                          className="sr-only"
                          checked={on}
                          onChange={() => {
                            const next = on ? selected.filter((x) => x !== a.id) : [...selected, a.id];
                            latest.current = { ...latest.current, selected: next };
                            setSelected(next);
                            touch();
                          }}
                        />
                        <span className="font-medium">{rulesFor(a.platform).name}</span>
                        <span className="text-muted">{a.display_name || a.account_id}</span>
                      </label>
                    );
                  })}
                </div>
              )}
            </fieldset>

            <Field label="Title (only for you, never published)">
              {(p) => (
                <Input
                  {...p}
                  value={title}
                  disabled={!editable}
                  maxLength={200}
                  onChange={(e) => {
                    latest.current = { ...latest.current, title: e.target.value };
                    setTitle(e.target.value);
                    touch();
                  }}
                />
              )}
            </Field>

            <Field label="What do you want to say?">
              {(p) => (
                <Textarea
                  {...p}
                  className="min-h-48"
                  value={content}
                  disabled={!editable}
                  onChange={(e) => {
                    latest.current = { ...latest.current, content: e.target.value };
                    setContent(e.target.value);
                    setAiGenerated(false);
                    touch();
                  }}
                />
              )}
            </Field>

            {aiGenerated && (
              <div className="flex items-center gap-2 text-xs text-muted" role="status">
                <Badge tone="primary">AI-generated</Badge>
                <span>Review and edit this draft before scheduling or publishing.</span>
              </div>
            )}

            {editable && (
              <div className="grid gap-2">
                <VoiceRecorder
                  disabled={!editable}
                  onTranscript={(text) => {
                    const next = content.trim() ? `${content.trimEnd()} ${text}` : text;
                    latest.current = { ...latest.current, content: next };
                    setContent(next);
                    setAiGenerated(true);
                    touch();
                  }}
                />
                {transcriptionConfig.data?.ai_adapt_enabled && (
                  <div>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      loading={adapt.isPending}
                      disabled={!content.trim() || platforms.length === 0}
                      onClick={() => adapt.mutate()}
                    >
                      <Sparkles aria-hidden /> Adapt for platforms
                    </Button>
                  </div>
                )}
              </div>
            )}

            {variants.length > 0 && (
              <div className="grid gap-2 rounded-md border border-line p-3">
                <p className="text-xs font-semibold text-muted">Suggested platform drafts</p>
                {variants.map((v) => (
                  <div key={v.platform} className="grid gap-1.5 rounded border border-line bg-surface-2/40 p-2.5 text-sm">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge tone="primary">{rulesFor(v.platform).name}</Badge>
                        {v.ai_generated && <Badge tone="info">AI-generated</Badge>}
                        {!v.ready_to_schedule && <Badge tone="danger">Not ready to schedule</Badge>}
                      </div>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          latest.current = { ...latest.current, content: v.content };
                          setContent(v.content);
                          setAiGenerated(v.ai_generated);
                          touch();
                        }}
                      >
                        Use in post
                      </Button>
                    </div>
                    <p className="whitespace-pre-wrap text-xs">{v.content}</p>
                    {v.rule_issues.map((issue) => (
                      <p key={issue} role="alert" className="text-xs text-danger">
                        {issue}
                      </p>
                    ))}
                  </div>
                ))}
              </div>
            )}

            <div className="grid gap-2">
              <p className="text-sm font-medium">Images and videos</p>
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragging(false);
                  if (editable) void addFiles(e.dataTransfer.files);
                }}
                className={cn("rounded-lg border-2 border-dashed p-5 text-center text-sm transition-colors", dragging ? "border-primary bg-primary-soft" : "border-line")}
              >
                <ImagePlus className="mx-auto mb-2 size-6 text-muted" aria-hidden />
                <p className="text-muted">Drop files here, or</p>
                <label className="mt-2 inline-flex">
                  <span className="inline-flex h-9 cursor-pointer items-center rounded-md border border-line bg-surface px-3 text-sm font-medium shadow-card has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring">
                    Choose files
                    <input
                      type="file"
                      multiple
                      accept="image/jpeg,image/png,image/gif,image/webp,video/mp4,video/quicktime,video/webm"
                      className="sr-only"
                      disabled={!editable}
                      onChange={(e) => {
                        if (e.target.files) void addFiles(e.target.files);
                        e.target.value = "";
                      }}
                    />
                  </span>
                </label>
              </div>
              {uploads.length > 0 && (
                <div role="status" className="grid gap-1 text-sm" aria-label="Upload progress">
                  {uploads.map((u) => (
                    <div key={u.name}>
                      <div className="flex justify-between">
                        <span className="truncate">{u.name}</span>
                        <span className="tabular-nums text-muted">{Math.round(u.progress * 100)}%</span>
                      </div>
                      <div className="h-1.5 overflow-hidden rounded-full bg-surface-2">
                        <div className="h-full origin-left bg-primary transition-transform" style={{ transform: `scaleX(${u.progress})` }} />
                      </div>
                    </div>
                  ))}
                </div>
              )}
              {uploadError && (
                <p role="alert" className="text-sm text-danger">
                  {uploadError}
                </p>
              )}
              {media.length > 0 && (
                <ul className="grid grid-cols-3 gap-2 sm:grid-cols-4">
                  {media.map((m) => (
                    <li key={m.id} className="group relative overflow-hidden rounded-md border border-line bg-surface-2">
                      {m.mime.startsWith("image/") ? (
                        <img src={m.url} alt={m.filename} className="aspect-square w-full object-cover" />
                      ) : (
                        <div className="grid aspect-square place-items-center p-2 text-center text-xs text-muted">{m.filename}</div>
                      )}
                      <span className="absolute bottom-0 left-0 right-0 truncate bg-black/60 px-1.5 py-0.5 text-[0.65rem] text-white">{formatBytes(m.size_bytes)}</span>
                      {editable && (
                        <button
                          type="button"
                          aria-label={`Remove ${m.filename}`}
                          onClick={() => removeMedia.mutate(m.id)}
                          className="absolute right-1 top-1 grid size-6 place-items-center rounded-full bg-black/60 text-white hover:bg-black/80"
                        >
                          <X className="size-3.5" aria-hidden />
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Card>
        </div>

        <div className="grid content-start gap-4">
          <h2 className="text-sm font-semibold text-muted">Previews</h2>
          {platforms.length === 0 ? (
            <EmptyState title="Pick an account to see a preview">Each platform has its own limits. They are checked as you type.</EmptyState>
          ) : (
            platforms.map((platform) => {
              const rules = rulesFor(platform);
              const issues = checkPost(platform, content, media.length);
              const left = rules.maxChars - content.length;
              return (
                <Card key={platform} className="p-4" aria-label={`${rules.name} preview`}>
                  <div className="mb-2 flex items-center justify-between">
                    <Badge tone="primary">{rules.name}</Badge>
                    <span className={cn("text-xs tabular-nums", left < 0 ? "font-semibold text-danger" : left < 20 ? "text-warning" : "text-muted")}>
                      {left < 0 ? `${-left} over` : `${left} left`}
                    </span>
                  </div>
                  <p className="whitespace-pre-wrap break-words text-sm">{content.slice(0, rules.maxChars) || <span className="text-muted">Your text appears here.</span>}</p>
                  {content.length > rules.maxChars && <p className="mt-1 text-xs text-danger">The rest would be cut off.</p>}
                  {media.length > 0 && (
                    <p className="mt-2 text-xs text-muted">
                      {media.length} file{media.length === 1 ? "" : "s"} · {rules.mediaNote}
                    </p>
                  )}
                  {issues.map((i) => (
                    <p key={i.text} role="alert" className="mt-2 flex items-start gap-1.5 text-xs font-medium text-danger">
                      <AlertCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden /> {i.text}
                    </p>
                  ))}
                </Card>
              );
            })
          )}

          <Card className="grid gap-3 p-4">
            <Button size="lg" loading={publish.isPending} disabled={cannotSend} onClick={() => publish.mutate()}>
              <Send aria-hidden /> Publish now
            </Button>
            <Button size="lg" variant="secondary" disabled={cannotSend} onClick={() => { setWhenError(undefined); setScheduleOpen(true); }}>
              <CalendarClock aria-hidden /> {status === "scheduled" ? "Change the time" : "Schedule…"}
            </Button>
            <Button
              variant="ghost"
              disabled={!editable || saveState === "saving"}
              onClick={() => {
                clearTimeout(timer.current);
                void doSave().then((id) => id && notify("Draft saved."));
              }}
            >
              Save draft <kbd className="ml-1 rounded border border-line px-1 text-xs text-muted">Ctrl S</kbd>
            </Button>
            {reason && <p className="text-xs text-muted">{reason}</p>}
          </Card>
        </div>
      </div>

      <Dialog
        open={scheduleOpen}
        onOpenChange={setScheduleOpen}
        title="Schedule this post"
        description={`Choose when it should go out. Times are in your time zone (${me.zone}).`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setScheduleOpen(false)}>
              Cancel
            </Button>
            <Button loading={schedule.isPending} onClick={() => { setWhenError(undefined); schedule.mutate(); }}>
              Schedule
            </Button>
          </>
        }
      >
        <Field label="Date and time" error={whenError}>
          {(p) => <Input {...p} type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />}
        </Field>
      </Dialog>

      <Dialog
        open={blocker.status === "blocked"}
        onOpenChange={(o) => !o && blocker.reset?.()}
        title="Leave without saving?"
        description="Your latest changes have not been saved yet."
        footer={
          <>
            <Button variant="ghost" onClick={() => blocker.proceed?.()}>
              Leave anyway
            </Button>
            <Button
              onClick={() => {
                clearTimeout(timer.current);
                void doSave().then((id) => (id ? blocker.proceed?.() : blocker.reset?.()));
              }}
            >
              Save and leave
            </Button>
          </>
        }
      />
    </>
  );
}
