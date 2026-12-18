import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { CheckCircle2, MailCheck } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, setCsrfToken, unwrap } from "@/api/client";
import { keys } from "@/api/queries";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/form";
import { notify, notifyError } from "@/lib/toast";

export const PASSWORD_MIN = 15;

function passwordProblem(value: string): string | undefined {
  if (!value) return undefined;
  if (value.length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters (${PASSWORD_MIN - value.length} to go). A few words in a row work well.`;
  return undefined;
}

function Heading({ title, children }: { title: string; children?: string }) {
  return (
    <div className="mb-6">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      {children && <p className="mt-1 text-sm text-muted">{children}</p>}
    </div>
  );
}

function rateLimitText(e: ApiError): string {
  return e.status === 429 && e.retryAfter ? `Too many attempts. Please wait ${e.retryAfter} seconds and try again.` : e.message;
}

// ---------------------------------------------------------------------------- log in
export function LoginPage() {
  const { next, verified } = useSearch({ from: "/public/login" });
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [formError, setFormError] = useState<string>();
  const [unverified, setUnverified] = useState(false);

  const login = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/login", { body: { email, password } })),
    onSuccess: (session) => {
      setCsrfToken(session.csrf_token);
      queryClient.setQueryData(keys.session, session);
      // Only follow a path on this site; a link that names another site is ignored.
      const target = next?.startsWith("/") && !next.startsWith("//") ? next : "/";
      void navigate({ to: target });
    },
    onError: (e) => {
      setUnverified(e instanceof ApiError && e.problem?.type.endsWith("email-not-verified") === true);
      setFormError(e instanceof ApiError ? rateLimitText(e) : "Something went wrong. Please try again.");
    },
  });
  const resend = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/resend-verification", { body: { email } })),
    onSuccess: () => notify("If that address has an account, a new link is on its way."),
    onError: (e) => notifyError(e),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setFormError(undefined);
    setUnverified(false);
    login.mutate();
  };

  return (
    <>
      <Heading title="Welcome back">Log in to plan and publish your posts.</Heading>
      {verified && (
        <p role="status" className="mb-4 flex items-center gap-2 rounded-md bg-success-soft px-3 py-2 text-sm text-success">
          <CheckCircle2 className="size-4" aria-hidden /> Your email is verified. You can log in now.
        </p>
      )}
      <form onSubmit={submit} className="grid gap-4" noValidate>
        <Field label="Email">
          {(p) => <Input {...p} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
        <Field label="Password">
          {(p) => <Input {...p} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        {formError && (
          <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">
            {formError}
          </p>
        )}
        {unverified && (
          <Button variant="secondary" loading={resend.isPending} onClick={() => resend.mutate()}>
            Send the verification link again
          </Button>
        )}
        <Button type="submit" loading={login.isPending} disabled={!email || !password}>
          Log in
        </Button>
      </form>
      <div className="mt-6 flex justify-between text-sm">
        <Link to="/forgot-password" className="text-primary hover:underline">
          Forgot your password?
        </Link>
        <Link to="/register" className="text-primary hover:underline">
          Create an account
        </Link>
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------- sign up
export function RegisterPage() {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [touched, setTouched] = useState(false);
  const [done, setDone] = useState(false);
  const [serverErrors, setServerErrors] = useState<ApiError>();

  const register = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/register", { body: { name, email, password } })),
    onSuccess: () => setDone(true),
    onError: (e) => (e instanceof ApiError ? setServerErrors(e) : notifyError(e)),
  });

  if (done)
    return (
      <div className="grid gap-3 text-center">
        <MailCheck className="mx-auto size-10 text-primary" aria-hidden />
        <h1 className="text-xl font-semibold">Check your email</h1>
        <p className="text-sm text-muted">
          We sent a verification link to <strong className="text-text">{email}</strong>. Open it to finish creating your account.
        </p>
        <Link to="/login" search={{ next: undefined, verified: undefined }} className="text-sm text-primary hover:underline">
          Back to log in
        </Link>
      </div>
    );

  const passwordError = serverErrors?.fieldMessage("password") ?? (touched ? passwordProblem(password) : undefined);
  return (
    <>
      <Heading title="Create your account">Free to use. You will confirm your email next.</Heading>
      <form
        className="grid gap-4"
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          setServerErrors(undefined);
          setTouched(true);
          if (!passwordProblem(password)) register.mutate();
        }}
      >
        <Field label="Your name" error={serverErrors?.fieldMessage("name")}>
          {(p) => <Input {...p} autoComplete="name" required value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Field label="Email" error={serverErrors?.fieldMessage("email")}>
          {(p) => <Input {...p} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
        <Field label="Password" hint={`At least ${PASSWORD_MIN} characters.`} error={passwordError}>
          {(p) => (
            <Input
              {...p}
              type="password"
              autoComplete="new-password"
              required
              value={password}
              onChange={(e) => {
                setPassword(e.target.value);
                setTouched(true);
              }}
            />
          )}
        </Field>
        {serverErrors && !serverErrors.problem?.errors?.length && (
          <p role="alert" className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">
            {rateLimitText(serverErrors)}
          </p>
        )}
        <Button type="submit" loading={register.isPending} disabled={!name || !email || !password}>
          Create account
        </Button>
      </form>
      <p className="mt-6 text-center text-sm text-muted">
        Already have an account?{" "}
        <Link to="/login" search={{ next: undefined, verified: undefined }} className="text-primary hover:underline">
          Log in
        </Link>
      </p>
    </>
  );
}

// ------------------------------------------------------------------- verify the email
export function VerifyEmailPage() {
  const { token } = useSearch({ from: "/verify-email" });
  const [state, setState] = useState<"working" | "ok" | "failed">(token ? "working" : "failed");
  const [message, setMessage] = useState("This link is missing its code. Open the link from the email again.");
  const sent = useRef(false);

  useEffect(() => {
    if (!token || sent.current) return;
    sent.current = true; // StrictMode runs effects twice in development; send only once
    unwrap(api.POST("/api/v1/auth/verify-email", { body: { token } }))
      .then(() => setState("ok"))
      .catch((e: unknown) => {
        setState("failed");
        setMessage(e instanceof ApiError ? e.message : "We could not check this link. Please try again.");
      });
  }, [token]);

  if (state === "working") return <Spinner label="Verifying your email…" />;
  if (state === "ok")
    return (
      <div className="grid gap-3 text-center">
        <CheckCircle2 className="mx-auto size-10 text-success" aria-hidden />
        <h1 className="text-xl font-semibold">Email verified</h1>
        <p className="text-sm text-muted">Your account is ready.</p>
        <Link to="/login" search={{ next: undefined, verified: true }} className="inline-flex h-10 items-center justify-center rounded-md bg-primary px-4 text-sm font-medium text-primary-fg">
          Log in
        </Link>
      </div>
    );
  return (
    <div className="grid gap-3 text-center">
      <h1 className="text-xl font-semibold">This link did not work</h1>
      <p role="alert" className="text-sm text-muted">
        {message}
      </p>
      <Link to="/login" search={{ next: undefined, verified: undefined }} className="text-sm text-primary hover:underline">
        Log in to request a new link
      </Link>
    </div>
  );
}

// -------------------------------------------------------------------- forgot / reset
export function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const forgot = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/forgot-password", { body: { email } })),
    onSuccess: () => setSent(true),
    onError: (e) => notifyError(e),
  });
  if (sent)
    return (
      <div className="grid gap-3 text-center">
        <MailCheck className="mx-auto size-10 text-primary" aria-hidden />
        <h1 className="text-xl font-semibold">Check your email</h1>
        <p className="text-sm text-muted">If an account exists for that address, a link to choose a new password is on its way.</p>
        <Link to="/login" search={{ next: undefined, verified: undefined }} className="text-sm text-primary hover:underline">
          Back to log in
        </Link>
      </div>
    );
  return (
    <>
      <Heading title="Reset your password">Enter your email and we will send you a link.</Heading>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          forgot.mutate();
        }}
      >
        <Field label="Email">
          {(p) => <Input {...p} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
        <Button type="submit" loading={forgot.isPending} disabled={!email}>
          Send the link
        </Button>
      </form>
    </>
  );
}

export function ResetPasswordPage() {
  const { token } = useSearch({ from: "/public/reset-password" });
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [serverError, setServerError] = useState<string>();
  const reset = useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/auth/reset-password", { body: { token: token ?? "", new_password: password } })),
    onSuccess: () => {
      notify("Password changed. Please log in.");
      void navigate({ to: "/login", search: { next: undefined, verified: undefined } });
    },
    onError: (e) => setServerError(e instanceof ApiError ? e.message : "Something went wrong."),
  });
  if (!token)
    return (
      <div className="grid gap-3 text-center">
        <h1 className="text-xl font-semibold">This link is incomplete</h1>
        <p className="text-sm text-muted">Open the link from your email again, or ask for a new one.</p>
        <Link to="/forgot-password" className="text-sm text-primary hover:underline">
          Ask for a new link
        </Link>
      </div>
    );
  return (
    <>
      <Heading title="Choose a new password" />
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setServerError(undefined);
          reset.mutate();
        }}
      >
        <Field label="New password" hint={`At least ${PASSWORD_MIN} characters.`} error={serverError ?? passwordProblem(password)}>
          {(p) => <Input {...p} type="password" autoComplete="new-password" required value={password} onChange={(e) => setPassword(e.target.value)} />}
        </Field>
        <Button type="submit" loading={reset.isPending} disabled={!!passwordProblem(password) || !password}>
          Change password
        </Button>
      </form>
    </>
  );
}
