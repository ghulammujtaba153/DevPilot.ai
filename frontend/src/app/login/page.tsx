"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { useToast } from "@/components/feedback";
import { Logo } from "@/components/logo";
import { useSession } from "@/components/session";
import { Alert, Button, cx, Field, Spinner } from "@/components/ui";
import { api, get } from "@/lib/api";
import type { AcceptResult } from "@/lib/types";

type Mode = "login" | "signup" | "token" | "invite";
interface SessionOut { token: string; user_id: string; organization_id: string | null }

export default function LoginPage() {
  const router = useRouter();
  const toast = useToast();
  const { ready, me, signIn } = useSession();
  const [mode, setMode] = useState<Mode>("login");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signupEnabled, setSignupEnabled] = useState(true);

  useEffect(() => { if (ready && me) router.replace("/dashboard"); }, [ready, me, router]);
  useEffect(() => {
    get<{ signup_enabled: boolean }>("/auth/config", undefined, { auth: false }).then((c) => setSignupEnabled(c.signup_enabled)).catch(() => {});
  }, []);

  const switchTo = (m: Mode) => { setMode(m); setError(null); };
  // /login?mode=signup opens on "Create account" (landing page links).
  useEffect(() => { if (new URLSearchParams(window.location.search).get("mode") === "signup") setMode("signup"); }, []);

  /** Run a form action: busy state, error display, then go to the dashboard. */
  const submit = (fn: (fd: FormData) => Promise<string | void>) => async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    setBusy(true); setError(null);
    try {
      const welcome = await fn(new FormData(form));
      form.reset();
      if (welcome) toast(welcome);
      router.replace("/dashboard");
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  };

  const onLogin = submit(async (fd) => {
    const r = await api<SessionOut>("POST", "/auth/login", { email: fd.get("email"), password: fd.get("password") }, { auth: false });
    await signIn(r.token);
  });

  const onSignup = submit(async (fd) => {
    if (fd.get("password") !== fd.get("confirm")) throw new Error("The two passwords don't match.");
    const r = await api<SessionOut>("POST", "/auth/signup", {
      email: fd.get("email"), password: fd.get("password"),
      display_name: String(fd.get("name") || "").trim() || null, organization_name: fd.get("org"),
    }, { auth: false });
    await signIn(r.token, r.organization_id);
    return "Account created. Welcome to DevPilot!";
  });

  const onToken = submit(async (fd) => {
    try { await signIn(String(fd.get("token") || "")); }
    catch (e) { throw new Error((e as Error).message === "invalid token" ? "That token is not valid or has been revoked." : (e as Error).message); }
  });

  const onInvite = submit(async (fd) => {
    const password = String(fd.get("password") || "");
    if (password && password !== fd.get("confirm")) throw new Error("The two passwords don't match.");
    let r: AcceptResult;
    try {
      r = await api<AcceptResult>("POST", "/invites/accept", {
        code: String(fd.get("code") || "").trim(), display_name: String(fd.get("name") || "").trim() || null, password: password || null,
      }, { auth: false });
    } catch (e) {
      const msg = (e as Error).message;
      throw new Error(msg.includes("account with this email exists")
        ? "You already have an account. Log in first, then accept the invite from the Account page." : msg);
    }
    if (!r.token) throw new Error("Invite accepted. Log in with your existing account.");
    await signIn(r.token, r.organization_id);
    return password ? "Welcome! You can now log in with your email and password." : "Welcome! Set a password under Account to log in by email next time.";
  });

  if (!ready || me) return <div className="flex min-h-screen items-center justify-center text-muted"><Spinner className="size-6" /></div>;

  const primary = mode === "login" || mode === "signup";
  return (
    <main className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-md">
        <div className="mb-8 flex flex-col items-center text-center">
          <Logo className="text-xl" />
          <p className="mt-3 text-sm text-muted">Label a GitHub issue, get a tested and reviewed pull request.</p>
        </div>

        <div className="rounded-2xl border border-border bg-surface p-6 shadow-sm">
          {primary && signupEnabled && (
            <div role="tablist" className="mb-5 grid grid-cols-2 gap-1 rounded-lg bg-surface-2 p-1 text-sm">
              {([["login", "Log in"], ["signup", "Create account"]] as const).map(([m, label]) => (
                <button key={m} role="tab" type="button" aria-selected={mode === m} onClick={() => switchTo(m)}
                  className={cx("rounded-md px-3 py-1.5 font-medium transition", mode === m ? "bg-surface shadow-sm" : "text-muted hover:text-fg")}>
                  {label}
                </button>
              ))}
            </div>
          )}
          {!primary && (
            <div className="mb-5 flex items-center justify-between">
              <h1 className="text-lg font-semibold">{mode === "token" ? "Sign in with an API token" : "Join with an invite"}</h1>
              <button type="button" onClick={() => switchTo("login")} className="link text-sm">← Back</button>
            </div>
          )}

          {error && <div className="mb-4"><Alert tone="bad">{error}</Alert></div>}

          {mode === "login" && (
            <form onSubmit={onLogin} className="space-y-4" key="login">
              <Field label="Email" htmlFor="email"><input id="email" name="email" type="email" required autoComplete="email" className="input" autoFocus /></Field>
              <Field label="Password" htmlFor="password"><input id="password" name="password" type="password" required autoComplete="current-password" className="input" /></Field>
              <Button type="submit" variant="primary" className="w-full" busy={busy}>Log in</Button>
              {signupEnabled && (
                <p className="text-center text-sm text-muted">New here? <button type="button" className="link" onClick={() => switchTo("signup")}>Create an account</button></p>
              )}
            </form>
          )}

          {mode === "signup" && (
            <form onSubmit={onSignup} className="space-y-4" key="signup">
              <Field label="Your name" htmlFor="name"><input id="name" name="name" maxLength={200} autoComplete="name" className="input" autoFocus /></Field>
              <Field label="Work email" htmlFor="email"><input id="email" name="email" type="email" required autoComplete="email" className="input" /></Field>
              <Field label="Organization name" htmlFor="org" hint="Your team or company. You'll be its owner and can invite others.">
                <input id="org" name="org" required maxLength={200} autoComplete="organization" className="input" placeholder="e.g. Acme Inc." />
              </Field>
              <PasswordFields />
              <Button type="submit" variant="primary" className="w-full" busy={busy}>Create account</Button>
              <p className="text-center text-sm text-muted">Already have an account? <button type="button" className="link" onClick={() => switchTo("login")}>Log in</button></p>
            </form>
          )}

          {mode === "token" && (
            <form onSubmit={onToken} className="space-y-4" key="token">
              <Field label="API token" htmlFor="token" hint="Kept in this browser tab only and cleared when you close it.">
                <input id="token" name="token" type="password" required autoComplete="off" spellCheck={false} className="input font-mono" placeholder="dp_…" autoFocus />
              </Field>
              <Button type="submit" variant="primary" className="w-full" busy={busy}>Sign in</Button>
            </form>
          )}

          {mode === "invite" && (
            <form onSubmit={onInvite} className="space-y-4" key="invite">
              <Field label="Invite code" htmlFor="code" hint="Your organization admin sent you this one-time code.">
                <input id="code" name="code" required minLength={10} autoComplete="off" spellCheck={false} className="input font-mono" autoFocus />
              </Field>
              <Field label="Your name (optional)" htmlFor="name"><input id="name" name="name" maxLength={200} autoComplete="name" className="input" /></Field>
              <PasswordFields optional />
              <Button type="submit" variant="primary" className="w-full" busy={busy}>Join organization</Button>
            </form>
          )}
        </div>

        {primary && (
          <div className="mt-6 flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-sm text-muted">
            <OtherWay onClick={() => switchTo("invite")}>I have an invite code</OtherWay>
            <OtherWay onClick={() => switchTo("token")}>Sign in with API token</OtherWay>
            <Link href="/help" className="hover:text-fg">Help</Link>
          </div>
        )}
      </div>
    </main>
  );
}

function OtherWay({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return <button type="button" onClick={onClick} className="hover:text-fg">{children}</button>;
}

function PasswordFields({ optional }: { optional?: boolean }) {
  return (
    <>
      <Field label={optional ? "Password (optional)" : "Password"} htmlFor="password"
        hint={optional ? "Set one to log in with your email next time." : "At least 8 characters."}>
        <input id="password" name="password" type="password" required={!optional} minLength={8} maxLength={200} autoComplete="new-password" className="input" />
      </Field>
      <Field label="Confirm password" htmlFor="confirm">
        <input id="confirm" name="confirm" type="password" required={!optional} minLength={8} maxLength={200} autoComplete="new-password" className="input" />
      </Field>
    </>
  );
}
