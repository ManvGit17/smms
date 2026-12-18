import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { api, ApiError, unwrap } from "@/api/client";
import { keys } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { Card, PageHeader } from "@/components/ui/feedback";
import { Field, Input, Select } from "@/components/ui/form";
import { useMe } from "@/lib/auth";
import { browserZone, TIMEZONES } from "@/lib/format";
import { useTheme, type ThemeChoice } from "@/lib/theme";
import { notify, notifyError } from "@/lib/toast";
import { PASSWORD_MIN } from "@/pages/auth";

function Section({ title, description, children }: { title: string; description: string; children: React.ReactNode }) {
  return (
    <Card className="p-5 sm:p-6">
      <h2 className="text-base font-semibold">{title}</h2>
      <p className="mb-4 mt-1 text-sm text-muted">{description}</p>
      {children}
    </Card>
  );
}

function ProfileForm() {
  const me = useMe();
  const queryClient = useQueryClient();
  const [name, setName] = useState(me.user.name);
  const [zone, setZone] = useState(me.user.timezone || browserZone());
  const [error, setError] = useState<ApiError>();
  const save = useMutation({
    mutationFn: () => unwrap(api.PATCH("/api/v1/users/me", { body: { name, timezone: zone } })),
    onSuccess: () => {
      notify("Profile saved.");
      void queryClient.invalidateQueries({ queryKey: keys.session });
    },
    onError: (e) => (e instanceof ApiError ? setError(e) : notifyError(e)),
  });
  const zones = TIMEZONES.includes(zone) ? TIMEZONES : [zone, ...TIMEZONES];
  return (
    <Section title="Profile" description="Times across the app are shown in your time zone. They are stored in UTC.">
      <form
        className="grid max-w-md gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setError(undefined);
          save.mutate();
        }}
      >
        <Field label="Name" error={error?.fieldMessage("name")}>
          {(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} required />}
        </Field>
        <Field label="Email" hint="Your email address cannot be changed here.">
          {(p) => <Input {...p} value={me.user.email} readOnly />}
        </Field>
        <Field label="Time zone" error={error?.fieldMessage("timezone")}>
          {(p) => (
            <Select {...p} value={zone} onChange={(e) => setZone(e.target.value)}>
              {zones.map((z) => (
                <option key={z} value={z}>
                  {z}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <div>
          <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
            Save changes
          </Button>
        </div>
      </form>
    </Section>
  );
}

function PasswordForm() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [error, setError] = useState<string>();
  const change = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/change-password", { body: { current_password: current, new_password: next } })),
    onSuccess: () => {
      notify("Password changed. Please log in again.");
      queryClient.clear();
      void navigate({ to: "/login", search: { next: undefined, verified: undefined } });
    },
    onError: (e) => setError(e instanceof ApiError ? e.message : "Something went wrong."),
  });
  const tooShort = next.length > 0 && next.length < PASSWORD_MIN;
  return (
    <Section title="Password" description="Changing your password logs you out everywhere, including this device.">
      <form
        className="grid max-w-md gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setError(undefined);
          change.mutate();
        }}
      >
        <Field label="Current password" error={error}>
          {(p) => <Input {...p} type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />}
        </Field>
        <Field label="New password" hint={`At least ${PASSWORD_MIN} characters.`} error={tooShort ? `${PASSWORD_MIN - next.length} more characters needed.` : undefined}>
          {(p) => <Input {...p} type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required />}
        </Field>
        <div>
          <Button type="submit" loading={change.isPending} disabled={!current || next.length < PASSWORD_MIN}>
            Change password
          </Button>
        </div>
      </form>
    </Section>
  );
}

function Appearance() {
  const [theme, setTheme] = useTheme();
  return (
    <Section title="Appearance" description="Choose how the app looks on this device.">
      <fieldset className="grid gap-2">
        <legend className="sr-only">Colour theme</legend>
        {(
          [
            ["system", "Match my device"],
            ["light", "Light"],
            ["dark", "Dark"],
          ] as [ThemeChoice, string][]
        ).map(([value, label]) => (
          <label key={value} className="flex items-center gap-2 text-sm">
            <input type="radio" name="theme" checked={theme === value} onChange={() => setTheme(value)} className="size-4 accent-[var(--c-primary)]" />
            {label}
          </label>
        ))}
      </fieldset>
    </Section>
  );
}

export function SettingsPage() {
  return (
    <>
      <PageHeader title="Settings" description="Your profile, password and appearance." />
      <div className="grid gap-6">
        <ProfileForm />
        <PasswordForm />
        <Appearance />
      </div>
    </>
  );
}
