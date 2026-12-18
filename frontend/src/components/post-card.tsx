import { Link } from "@tanstack/react-router";
import { ImageOff } from "lucide-react";
import type { Post } from "@/api/queries";
import { PostStatusBadge } from "@/components/post-status";
import { formatDateTime } from "@/lib/format";
import { rulesFor } from "@/lib/platforms";

export function PostThumb({ post }: { post: Post }) {
  const image = post.media.find((m) => m.mime.startsWith("image/"));
  return image ? (
    <img src={image.url} alt="" className="size-14 shrink-0 rounded-md object-cover" loading="lazy" />
  ) : (
    <div className="grid size-14 shrink-0 place-items-center rounded-md bg-surface-2 text-muted" aria-hidden>
      <ImageOff className="size-5" />
    </div>
  );
}

/** One post in a list: thumbnail, text, where it goes and when. */
export function PostRow({ post, zone, actions }: { post: Post; zone: string; actions?: React.ReactNode }) {
  const when = post.published_at ?? post.scheduled_at;
  return (
    <li className="flex flex-wrap items-center gap-3 py-3">
      <PostThumb post={post} />
      <Link to="/posts/$postId" params={{ postId: post.id }} className="min-w-0 flex-1 basis-56 rounded-md">
        <p className="truncate font-medium">{post.title || post.content || "Untitled post"}</p>
        <p className="truncate text-xs text-muted">
          {post.targets.length === 0 ? "No accounts chosen" : post.targets.map((t) => rulesFor(t.platform).name).join(", ")}
          {when ? ` · ${formatDateTime(when, zone)}` : ""}
        </p>
        {post.message && post.status !== "published" && <p className="mt-0.5 truncate text-xs text-danger">{post.message}</p>}
      </Link>
      <PostStatusBadge status={post.status} />
      {actions}
    </li>
  );
}
