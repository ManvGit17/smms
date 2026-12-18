import type { PostStatus, Target } from "@/api/queries";
import { Badge, type Tone } from "@/components/ui/feedback";

const POST: Record<PostStatus, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "neutral" },
  scheduled: { label: "Scheduled", tone: "info" },
  queued: { label: "Waiting to send", tone: "info" },
  publishing: { label: "Publishing", tone: "primary" },
  published: { label: "Published", tone: "success" },
  partially_failed: { label: "Partly failed", tone: "warning" },
  failed: { label: "Failed", tone: "danger" },
  needs_review: { label: "Needs your decision", tone: "warning" },
};

const TARGET: Record<Target["status"], { label: string; tone: Tone }> = {
  pending: { label: "Not sent yet", tone: "neutral" },
  queued: { label: "Waiting to send", tone: "info" },
  publishing: { label: "Publishing", tone: "primary" },
  waiting: { label: "Will retry", tone: "warning" },
  published: { label: "Published", tone: "success" },
  failed: { label: "Failed", tone: "danger" },
  needs_review: { label: "Needs your decision", tone: "warning" },
};

export function PostStatusBadge({ status }: { status: PostStatus }) {
  const s = POST[status];
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

export function TargetStatusBadge({ status }: { status: Target["status"] }) {
  const s = TARGET[status];
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

export const POST_STATUS_LABEL = (s: PostStatus) => POST[s].label;
