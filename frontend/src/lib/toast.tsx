import { toast } from "sonner";
import { ApiError } from "@/api/client";

/** A short message that goes away by itself. */
export function notify(message: string): void {
  toast.success(message);
}

export function notifyError(error: unknown, fallback = "Something went wrong. Please try again."): void {
  toast.error(error instanceof ApiError ? error.message : fallback);
}

/** The pattern used instead of "Are you sure?" dialogs: do it now, offer Undo for a while.
 *  `undo` should put things back; for deletes it is usually a re-create or a cancel of a
 *  delayed request (see `deferred`). */
export function notifyWithUndo(message: string, undo: () => void | Promise<void>): void {
  toast(message, { duration: 7000, action: { label: "Undo", onClick: () => void undo() } });
}

/** Run `commit` after `ms` unless the person presses Undo first. Used for deletes: the item
 *  disappears from the list at once (optimistic), the real request is sent after the Undo
 *  window, and Undo simply cancels it. Nothing is ever deleted that the person could still
 *  take back. */
export function deferred(message: string, commit: () => Promise<unknown>, onUndo: () => void, ms = 6000): void {
  let cancelled = false;
  const timer = setTimeout(() => {
    if (!cancelled) void commit();
  }, ms);
  toast(message, {
    duration: ms,
    action: {
      label: "Undo",
      onClick: () => {
        cancelled = true;
        clearTimeout(timer);
        onUndo();
      },
    },
  });
}
