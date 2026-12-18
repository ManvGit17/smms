import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, Outlet, useNavigate, useRouterState } from "@tanstack/react-router";
import { Command } from "cmdk";
import {
  BarChart3,
  Calendar,
  Check,
  ChevronsUpDown,
  FileText,
  Keyboard,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu as MenuIcon,
  Monitor,
  Moon,
  PenSquare,
  Plug,
  Settings,
  Sun,
  UserRound,
  Users,
} from "lucide-react";
import { Dialog as RadixDialog } from "radix-ui";
import { Suspense, useState, type ComponentType, type ReactNode } from "react";
import { api, setCsrfToken, unwrap } from "@/api/client";
import { keys, workspacesQuery, type Session } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/feedback";
import { Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from "@/components/ui/overlay";
import { useMe, type Permission } from "@/lib/auth";
import { useLiveUpdates } from "@/lib/live";
import { ShortcutsSheet, useGlobalShortcuts } from "@/lib/shortcuts";
import { useTheme } from "@/lib/theme";
import { browserZone } from "@/lib/format";
import { notify, notifyError } from "@/lib/toast";
import { cn } from "@/lib/utils";

interface NavItem {
  to: "/" | "/compose" | "/drafts" | "/queue" | "/calendar" | "/accounts" | "/analytics" | "/team";
  label: string;
  icon: ComponentType<{ className?: string }>;
  needs?: Permission;
}

const NAV: NavItem[] = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/compose", label: "New post", icon: PenSquare, needs: "edit_posts" },
  { to: "/drafts", label: "Drafts", icon: FileText },
  { to: "/queue", label: "Queue", icon: ListChecks },
  { to: "/calendar", label: "Calendar", icon: Calendar },
  { to: "/accounts", label: "Accounts", icon: Plug },
  { to: "/analytics", label: "Analytics", icon: BarChart3, needs: "view_analytics" },
  { to: "/team", label: "Team", icon: Users, needs: "manage_members" },
];

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const me = useMe();
  return (
    <nav aria-label="Main" className="grid gap-1">
      {NAV.filter((n) => !n.needs || me.can(n.needs)).map(({ to, label, icon: Icon }) => (
        <Link
          key={to}
          to={to}
          {...(to === "/compose" ? { search: { draft: undefined } } : {})}
          onClick={onNavigate}
          activeOptions={{ exact: to === "/" }}
          className="flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium text-muted transition-colors hover:bg-surface-2 hover:text-text"
          activeProps={{ className: "bg-primary-soft text-primary hover:bg-primary-soft hover:text-primary", "aria-current": "page" }}
        >
          <Icon className="size-4" aria-hidden />
          {label}
        </Link>
      ))}
    </nav>
  );
}

function Brand() {
  return (
    <Link to="/" className="flex items-center gap-2 px-3 py-1 text-lg font-semibold tracking-tight">
      <span className="grid size-7 place-items-center rounded-lg bg-primary text-sm text-primary-fg" aria-hidden>
        S
      </span>
      SMMS
    </Link>
  );
}

function WorkspaceSwitcher() {
  const me = useMe();
  const queryClient = useQueryClient();
  const { data } = useQuery(workspacesQuery);
  const switchTo = useMutation({
    mutationFn: async (id: string) => unwrap(api.PUT("/api/v1/auth/workspace", { body: { workspace_id: id } })),
    onSuccess: (session) => {
      setCsrfToken(session.csrf_token);
      queryClient.clear(); // everything on screen belonged to the other workspace
      queryClient.setQueryData(keys.session, session);
      void queryClient.invalidateQueries();
    },
    onError: (e) => notifyError(e),
  });
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button variant="secondary" className="max-w-56 justify-between" aria-label={`${me.workspace.name}, switch workspace`}>
          <span className="truncate">{me.workspace.name}</span>
          <ChevronsUpDown className="opacity-60" aria-hidden />
        </Button>
      </MenuTrigger>
      <MenuContent align="start">
        <MenuLabel>Switch workspace</MenuLabel>
        {data?.items.map((w) => (
          <MenuItem key={w.id} onSelect={() => w.id !== me.workspace.id && switchTo.mutate(w.id)}>
            <Check className={cn(w.id === me.workspace.id ? "opacity-100" : "opacity-0")} aria-hidden />
            <span className="flex-1 truncate">{w.name}</span>
            <span className="text-xs text-muted">{w.role}</span>
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  );
}

function ThemeMenu() {
  const [theme, setTheme] = useTheme();
  const Icon = theme === "dark" ? Moon : theme === "light" ? Sun : Monitor;
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="Colour theme">
          <Icon aria-hidden />
        </Button>
      </MenuTrigger>
      <MenuContent>
        {(["system", "light", "dark"] as const).map((t) => (
          <MenuItem key={t} onSelect={() => setTheme(t)}>
            <Check className={cn(theme === t ? "opacity-100" : "opacity-0")} aria-hidden />
            {t === "system" ? "Match my device" : t === "light" ? "Light" : "Dark"}
          </MenuItem>
        ))}
      </MenuContent>
    </Menu>
  );
}

function UserMenu({ onHelp }: { onHelp: () => void }) {
  const me = useMe();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const logout = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/logout")).catch(() => undefined),
    onSettled: () => {
      queryClient.clear();
      void navigate({ to: "/login", search: { next: undefined, verified: undefined } });
    },
  });
  return (
    <Menu>
      <MenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={`Account menu for ${me.user.name}`} className="rounded-full bg-primary-soft text-primary">
          <UserRound aria-hidden />
        </Button>
      </MenuTrigger>
      <MenuContent>
        <MenuLabel>
          {me.user.name} · {me.workspace.role}
        </MenuLabel>
        <MenuItem onSelect={() => void navigate({ to: "/settings" })}>
          <Settings aria-hidden /> Settings
        </MenuItem>
        <MenuItem onSelect={onHelp}>
          <Keyboard aria-hidden /> Keyboard shortcuts
        </MenuItem>
        <MenuSeparator />
        <MenuItem onSelect={() => logout.mutate()}>
          <LogOut aria-hidden /> Log out
        </MenuItem>
      </MenuContent>
    </Menu>
  );
}

function CommandPalette({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const me = useMe();
  const navigate = useNavigate();
  const run = (fn: () => void) => () => {
    onOpenChange(false);
    fn();
  };
  const [, setTheme] = useTheme();
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="fixed inset-0 z-40 animate-fade-in bg-black/50" />
        <RadixDialog.Content className="fixed left-1/2 top-[15vh] z-50 w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 animate-pop-in overflow-hidden rounded-xl border border-line bg-surface shadow-pop">
          <RadixDialog.Title className="sr-only">Command palette</RadixDialog.Title>
          <RadixDialog.Description className="sr-only">Type to find a page or an action.</RadixDialog.Description>
          <Command label="Command palette" className="flex flex-col">
            <Command.Input placeholder="Go to a page or run an action…" className="h-12 border-b border-line bg-transparent px-4 text-sm outline-none placeholder:text-muted" />
            <Command.List className="max-h-80 overflow-auto p-2">
              <Command.Empty className="px-3 py-6 text-center text-sm text-muted">Nothing matches that.</Command.Empty>
              <Command.Group heading="Go to" className="text-xs text-muted [&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:py-1.5">
                {NAV.filter((n) => !n.needs || me.can(n.needs)).map(({ to, label, icon: Icon }) => (
                  <Command.Item
                    key={to}
                    value={`go ${label}`}
                    onSelect={run(() => void navigate(to === "/compose" ? { to, search: { draft: undefined } } : { to }))}
                    className="flex cursor-default items-center gap-3 rounded-md px-3 py-2 text-sm text-text data-[selected=true]:bg-surface-2"
                  >
                    <Icon className="size-4" aria-hidden /> {label}
                  </Command.Item>
                ))}
                <Command.Item value="go settings" onSelect={run(() => void navigate({ to: "/settings" }))} className="flex cursor-default items-center gap-3 rounded-md px-3 py-2 text-sm text-text data-[selected=true]:bg-surface-2">
                  <Settings className="size-4" aria-hidden /> Settings
                </Command.Item>
              </Command.Group>
              <Command.Group heading="Actions" className="text-xs text-muted [&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:py-1.5">
                {(["light", "dark", "system"] as const).map((t) => (
                  <Command.Item key={t} value={`Use ${t === "system" ? "my device's" : t} theme`} onSelect={run(() => setTheme(t))} className="flex cursor-default items-center gap-3 rounded-md px-3 py-2 text-sm text-text data-[selected=true]:bg-surface-2">
                    <Sun className="size-4" aria-hidden /> Use {t === "system" ? "my device's" : t} theme
                  </Command.Item>
                ))}
              </Command.Group>
            </Command.List>
          </Command>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

function LiveDot() {
  const state = useLiveUpdates();
  const text = state === "live" ? "Live" : state === "offline" ? "Reconnecting…" : "Connecting…";
  return (
    <span className="hidden items-center gap-2 text-xs text-muted sm:flex" role="status" aria-label={`Live updates: ${text}`}>
      <span className={cn("size-2 rounded-full", state === "live" ? "bg-success" : "bg-warning")} aria-hidden />
      {text}
    </span>
  );
}

const ZONE_DISMISSED = "smms-zone-dismissed";

/** New accounts start in UTC. If this device is somewhere else, offer to switch, because a
 *  time typed for a schedule is read in the profile's zone. Never changed without asking. */
function TimeZoneNotice() {
  const me = useMe();
  const queryClient = useQueryClient();
  const device = browserZone();
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(ZONE_DISMISSED) === "1";
    } catch {
      return false;
    }
  });
  const change = useMutation({
    mutationFn: () => unwrap(api.PATCH("/api/v1/users/me", { body: { timezone: device } })),
    onSuccess: () => {
      notify(`Time zone set to ${device}.`);
      // Show the new zone at once; then confirm with the server.
      queryClient.setQueryData<Session | null>(keys.session, (old) => (old ? { ...old, user: { ...old.user, timezone: device } } : old));
      void queryClient.invalidateQueries({ queryKey: keys.session });
    },
    onError: (e) => notifyError(e),
  });
  if (hidden || me.user.timezone !== "UTC" || device === "UTC") return null;
  const dismiss = () => {
    try {
      localStorage.setItem(ZONE_DISMISSED, "1");
    } catch {
      /* it just comes back next time */
    }
    setHidden(true);
  };
  return (
    <div role="region" aria-label="Time zone" className="flex flex-wrap items-center gap-3 border-b border-line bg-info-soft px-4 py-2 text-sm text-info">
      <span className="flex-1">
        Your times are shown in UTC, but this device is in {device}. Times you type for scheduling use your profile's zone.
      </span>
      <Button size="sm" loading={change.isPending} onClick={() => change.mutate()}>
        Use {device}
      </Button>
      <Button size="sm" variant="ghost" onClick={dismiss}>
        Keep UTC
      </Button>
    </div>
  );
}

function PageSkeleton(): ReactNode {
  return (
    <div className="grid gap-4" aria-busy="true" aria-label="Loading page">
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-32 w-full" />
      <Skeleton className="h-32 w-full" />
    </div>
  );
}

export function Shell() {
  const me = useMe();
  const [navOpen, setNavOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const [palette, setPalette] = useState(false);
  useGlobalShortcuts(me.can("edit_posts"), () => setHelp(true), () => setPalette((p) => !p));
  const pathname = useRouterState({ select: (s) => s.location.pathname });

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[15rem_1fr]">
      <a href="#main" className="sr-only-focusable fixed left-3 top-3 z-50 rounded-md bg-primary px-3 py-2 text-primary-fg">
        Skip to content
      </a>
      <aside className="sticky top-0 hidden h-dvh flex-col gap-6 border-r border-line bg-surface p-4 lg:flex">
        <Brand />
        <NavLinks />
        <div className="mt-auto text-xs text-muted">
          <button type="button" className="underline-offset-2 hover:underline" onClick={() => setHelp(true)}>
            Keyboard shortcuts (?)
          </button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b border-line bg-surface/90 px-4 backdrop-blur">
          <RadixDialog.Root open={navOpen} onOpenChange={setNavOpen}>
            <RadixDialog.Trigger asChild>
              <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open navigation">
                <MenuIcon aria-hidden />
              </Button>
            </RadixDialog.Trigger>
            <RadixDialog.Portal>
              <RadixDialog.Overlay className="fixed inset-0 z-40 animate-fade-in bg-black/50 lg:hidden" />
              <RadixDialog.Content className="fixed inset-y-0 left-0 z-50 flex w-64 animate-fade-in flex-col gap-6 border-r border-line bg-surface p-4 lg:hidden">
                <RadixDialog.Title className="sr-only">Navigation</RadixDialog.Title>
                <RadixDialog.Description className="sr-only">Pages of the app</RadixDialog.Description>
                <Brand />
                <NavLinks onNavigate={() => setNavOpen(false)} />
              </RadixDialog.Content>
            </RadixDialog.Portal>
          </RadixDialog.Root>
          <WorkspaceSwitcher />
          <div className="ml-auto flex items-center gap-1">
            <LiveDot />
            <Button variant="secondary" size="sm" className="hidden md:inline-flex" onClick={() => setPalette(true)}>
              Search or jump to… <kbd className="ml-2 rounded border border-line px-1 text-xs text-muted">Ctrl K</kbd>
            </Button>
            <ThemeMenu />
            <UserMenu onHelp={() => setHelp(true)} />
          </div>
        </header>

        <TimeZoneNotice />
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-6 lg:py-8">
          <Suspense fallback={<PageSkeleton />}>
            <div key={pathname} className="animate-fade-in">
              <Outlet />
            </div>
          </Suspense>
        </main>
      </div>

      <ShortcutsSheet open={help} onOpenChange={setHelp} />
      <CommandPalette open={palette} onOpenChange={setPalette} />
    </div>
  );
}
