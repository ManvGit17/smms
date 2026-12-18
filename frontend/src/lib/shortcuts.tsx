import { useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Dialog } from "@/components/ui/overlay";

export const SHORTCUTS: { keys: string; action: string }[] = [
  { keys: "Ctrl/Cmd + K", action: "Open the command palette" },
  { keys: "?", action: "Show this list" },
  { keys: "N", action: "New post" },
  { keys: "G then D", action: "Go to the dashboard" },
  { keys: "G then Q", action: "Go to the queue" },
  { keys: "G then C", action: "Go to the calendar" },
  { keys: "G then F", action: "Go to drafts" },
  { keys: "G then A", action: "Go to accounts" },
  { keys: "Ctrl/Cmd + S", action: "Save the draft (in the composer)" },
  { keys: "Esc", action: "Close a dialog or menu" },
];

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
}

/** Single-key shortcuts. They never fire while someone is typing in a field. */
export function useGlobalShortcuts(canEdit: boolean, openHelp: () => void, openPalette: () => void): void {
  const navigate = useNavigate();
  useEffect(() => {
    let awaitingGo = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        openPalette();
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e.target)) return;
      if (awaitingGo) {
        awaitingGo = false;
        clearTimeout(timer);
        const go = { d: "/", q: "/queue", c: "/calendar", f: "/drafts", a: "/accounts" } as const;
        const to = go[e.key.toLowerCase() as keyof typeof go];
        if (to) {
          e.preventDefault();
          void navigate({ to });
        }
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        openHelp();
      } else if (e.key.toLowerCase() === "n" && canEdit) {
        e.preventDefault();
        void navigate({ to: "/compose", search: { draft: undefined } });
      } else if (e.key.toLowerCase() === "g") {
        awaitingGo = true;
        timer = setTimeout(() => (awaitingGo = false), 1200);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      clearTimeout(timer);
    };
  }, [canEdit, navigate, openHelp, openPalette]);
}

export function ShortcutsSheet({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Keyboard shortcuts" description="Shortcuts that use a single key work when you are not typing in a field.">
      <dl className="grid gap-2 text-sm">
        {SHORTCUTS.map((s) => (
          <div key={s.keys} className="flex items-center justify-between gap-4">
            <dt className="text-muted">{s.action}</dt>
            <dd>
              <kbd className="rounded border border-line bg-surface-2 px-1.5 py-0.5 font-mono text-xs">{s.keys}</kbd>
            </dd>
          </div>
        ))}
      </dl>
    </Dialog>
  );
}

export function useToggle(initial = false): [boolean, (v?: boolean) => void] {
  const [on, setOn] = useState(initial);
  return [on, (v) => setOn((cur) => (v === undefined ? !cur : v))];
}
