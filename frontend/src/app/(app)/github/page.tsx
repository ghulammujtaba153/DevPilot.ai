"use client";

import Link from "next/link";
import { type FormEvent, useEffect, useState } from "react";
import { RequireOrg } from "@/components/app-shell";
import { CLASSIC_TOKEN_URL, FINE_GRAINED_URL, TokenGuide } from "@/components/github-help";
import { GitHubMark } from "@/components/github-mark";
import { useConfirm, useToast } from "@/components/feedback";
import { useSession } from "@/components/session";
import { ActionButton, Alert, Badge, Button, Card, cx, EmptyState, ErrorBlock, Field, LoadingBlock, PageHeader } from "@/components/ui";
import { del, get, post } from "@/lib/api";
import { GH_CHANNEL, GH_STATE_KEY } from "@/lib/github";
import type { GitHubConnections, GitHubInstallation, Repository } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export default function GitHubPage() {
  return <RequireOrg><GitHubView /></RequireOrg>;
}

function GitHubView() {
  const { orgId, org, isAdmin } = useSession();
  const toast = useToast();
  const gh = useApi((s) => get<GitHubConnections>(`/organizations/${orgId}/github`, undefined, { signal: s }), [orgId]);
  const repos = useApi((s) => get<Repository[]>("/repositories", { organization_id: orgId }, { signal: s }), [orgId]);
  const [connecting, setConnecting] = useState<false | "install" | "link">(false);
  const [waiting, setWaiting] = useState(false);

  /** Only when the operator runs a shared GitHub App (optional): install it / link an existing installation. */
  async function connectApp(kind: "install" | "link") {
    const tab = window.open("about:blank", "_blank"); // synchronous, so popup blockers allow it
    setConnecting(kind);
    try {
      const r = await post<{ install_url: string; authorize_url: string; state: string }>(`/organizations/${orgId}/github/connect`);
      const url = kind === "link" ? r.authorize_url : r.install_url;
      window.sessionStorage.setItem(GH_STATE_KEY, r.state);
      if (tab && !tab.closed) { tab.opener = null; tab.location.href = url; setWaiting(true); }
      else window.location.assign(url);
    } catch (e) { tab?.close(); toast((e as Error).message, true); }
    finally { setConnecting(false); }
  }
  const reloadAll = async () => { await Promise.all([gh.reload(true), repos.reload(true)]); };

  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const ch = new BroadcastChannel(GH_CHANNEL);
    ch.onmessage = (ev) => {
      if (ev.data?.type !== "linked") return;
      setWaiting(false);
      toast(`Connected ${ev.data.account ?? "GitHub account"}`);
      void gh.reload(true); void repos.reload(true);
    };
    return () => ch.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orgId]);

  if (gh.error && !gh.data) return <ErrorBlock error={gh.error} onRetry={() => gh.reload()} />;
  if (!gh.data) return <LoadingBlock />;
  const d = gh.data;
  const appConnect = isAdmin && d.connect_available;
  const active = d.installations;

  return (
    <>
      <PageHeader
        title="GitHub"
        description={<>Connect your personal GitHub account or a GitHub organization to <b className="text-fg">{org?.name}</b>. DevPilot works only on the repositories your token can write to.</>}
      />

      <div className="space-y-6">
        {!isAdmin && <Alert tone="info">Only organization admins and owners can connect or disconnect GitHub accounts.</Alert>}
        {isAdmin && d.token_connect_available && <TokenConnectCard orgId={orgId!} onConnected={reloadAll} />}
        {isAdmin && d.token_connect_available && active.length === 0 && <TokenGuide compact />}
        {isAdmin && !d.token_connect_available && (
          <Alert tone="warn" title="Credential storage is not configured">
            The server operator must set <code className="code">DEVPILOT_CREDENTIALS_ENCRYPTION_KEYS</code> so tokens can be stored encrypted.
          </Alert>
        )}

        {waiting && (
          <Alert tone="info" title="Finish connecting in the new tab">
            GitHub opened in a new tab; this page updates by itself when you&apos;re done.{" "}
            <button type="button" className="underline" onClick={() => { setWaiting(false); void reloadAll(); }}>Refresh now</button>
          </Alert>
        )}

        <div>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Connected accounts</h2>
            {appConnect && (
              <div className="flex gap-2">
                <Button size="sm" busy={connecting === "link"} onClick={() => connectApp("link")}>Link App installation</Button>
                <Button size="sm" busy={connecting === "install"} onClick={() => connectApp("install")}><GitHubMark />Install GitHub App</Button>
              </div>
            )}
          </div>
          {active.length === 0 ? (
            <EmptyState title="No GitHub account connected yet">
              {isAdmin ? "Enter your GitHub account and a token above to connect it." : "Ask an admin to connect a GitHub account."}
            </EmptyState>
          ) : (
            <div className="space-y-4">
              {active.map((i) => (
                <AccountCard key={i.id} i={i} repos={(repos.data ?? []).filter((r) => r.installation_id === i.id)}
                  reposLoading={repos.loading && !repos.data} isAdmin={isAdmin} orgId={orgId!} onChange={reloadAll} />
              ))}
            </div>
          )}
        </div>

        <HowItWorks />
        {isAdmin && d.token_connect_available && active.length > 0 && (
          <details className="group rounded-xl border border-border bg-surface">
            <summary className="cursor-pointer list-none px-5 py-4 text-sm font-semibold marker:hidden">
              <span className="mr-2 inline-block text-muted transition group-open:rotate-90">›</span>
              Need a new token? How to create one
            </summary>
            <div className="px-1 pb-1"><TokenGuide compact /></div>
          </details>
        )}
        <p className="text-center text-xs text-muted">
          Stuck? See <Link href="/help#troubleshooting" className="link">troubleshooting</Link> or the <Link href="/help" className="link">full help</Link>.
        </p>
      </div>
    </>
  );
}

// ---------------------------------------------------------------- connect with the organization's own token

function TokenConnectCard({ orgId, onConnected }: { orgId: string; onConnected: () => Promise<void> }) {
  const toast = useToast();
  const [account, setAccount] = useState("");
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await post<{ installation: GitHubInstallation | null }>(`/organizations/${orgId}/github/connect-token`, { account, token });
      setAccount("");
      const n = r.installation?.repositories ?? 0;
      toast(`Connected ${r.installation?.account_login ?? account}: ${n} ${n === 1 ? "repository" : "repositories"}`);
      await onConnected();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setToken(""); // never keep the token in the page after submitting
      setBusy(false);
    }
  }

  return (
    <Card title="Connect GitHub"
      description="Enter a GitHub username or organization and a GitHub token. The token is stored encrypted for this organization only and is never shown again.">
      <form onSubmit={submit} className="grid gap-4 lg:grid-cols-[1fr_1.4fr_auto] lg:items-start" autoComplete="off">
        <Field label="GitHub username or organization" htmlFor="gh-account" hint="Whose repositories DevPilot should work on">
          <input id="gh-account" className="input" required maxLength={39} placeholder="octocat" value={account}
            onChange={(e) => setAccount(e.target.value)} spellCheck={false} autoCapitalize="none" />
        </Field>
        <Field label="GitHub token" htmlFor="gh-token"
          hint={<>
            <a href={CLASSIC_TOKEN_URL} target="_blank" rel="noopener noreferrer" className="link">Classic token ↗</a> with the{" "}
            <code className="code">repo</code> scope, or a{" "}
            <a href={FINE_GRAINED_URL} target="_blank" rel="noopener noreferrer" className="link">fine-grained token ↗</a> with
            Contents, Pull requests and Issues: read &amp; write. <Link href="/help#github-token" className="link">Step-by-step guide</Link>
          </>}>
          <input id="gh-token" className="input font-mono" type="password" required minLength={20} placeholder="ghp_… or github_pat_…"
            value={token} onChange={(e) => setToken(e.target.value)} autoComplete="new-password" spellCheck={false} />
        </Field>
        <div className="lg:pt-6">
          <Button type="submit" variant="primary" busy={busy} disabled={!account || !token}><GitHubMark />Connect</Button>
        </div>
      </form>
      {error && <div className="mt-4"><Alert tone="bad" title="Could not connect">{error}</Alert></div>}
      <p className="mt-4 text-xs text-muted">
        Pull requests are opened with this token, so they appear as the token&apos;s GitHub user. Submitting again for the same account replaces its token.
      </p>
    </Card>
  );
}

// ---------------------------------------------------------------- connected account
function AccountCard({ i, repos, reposLoading, isAdmin, orgId, onChange }: {
  i: GitHubInstallation; repos: Repository[]; reposLoading: boolean; isAdmin: boolean; orgId: string; onChange: () => Promise<void>;
}) {
  const toast = useToast();
  const confirm = useConfirm();
  const isOrg = i.account_type === "Organization";
  const isToken = i.auth_type === "token";
  return (
    <section className="rounded-xl border border-border bg-surface shadow-sm">
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-border px-5 py-4">
        <div className="flex items-center gap-3">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={`https://github.com/${i.account_login}.png?size=80`} alt="" width={40} height={40}
            className={cx("size-10 border border-border bg-surface-2", isOrg ? "rounded-lg" : "rounded-full")} />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <a href={`https://github.com/${i.account_login}`} target="_blank" rel="noopener noreferrer" className="font-semibold hover:text-accent">{i.account_login}</a>
              <Badge tone={isOrg ? "info" : "neutral"}>{isOrg ? "organization" : "personal account"}</Badge>
              {i.suspended
                ? <Badge tone="warn" dot>{isToken ? "token rejected by GitHub" : "suspended on GitHub"}</Badge>
                : <Badge tone="ok" dot>connected</Badge>}
            </div>
            <div className="mt-0.5 text-xs text-muted">
              {i.repositories} {i.repositories === 1 ? "repository" : "repositories"}
              {isToken
                ? <> · token <code className="code">{i.token_hint}</code>{i.token_login && <> of {i.token_login}</>}</>
                : <> · via GitHub App</>}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <a href={i.manage_url} target="_blank" rel="noopener noreferrer"
            className="inline-flex h-8 items-center rounded-md border border-border bg-surface px-2.5 text-xs font-medium hover:bg-surface-2">
            {isToken ? "Repositories on GitHub ↗" : "Choose repositories on GitHub ↗"}
          </a>
          {isAdmin && (
            <>
              <ActionButton size="sm" onAction={async () => {
                try { const r = await post<GitHubInstallation>(`/organizations/${orgId}/github/installations/${i.id}/sync`); toast(`Synced ${r.repositories} repositories from GitHub`); await onChange(); }
                catch (e) { toast((e as Error).message, true); await onChange(); }
              }}>Sync</ActionButton>
              <ActionButton size="sm" variant="danger" onAction={async () => {
                if (!(await confirm({ title: `Disconnect ${i.account_login}?`, message: isToken
                  ? `DevPilot will stop working on ${i.account_login}'s repositories and delete the stored token. You may also want to revoke the token on GitHub.`
                  : `DevPilot will stop working on ${i.account_login}'s repositories. The App stays installed on GitHub until you uninstall it there.`, confirmLabel: "Disconnect" }))) return;
                try { await del(`/organizations/${orgId}/github/installations/${i.id}`); toast(`${i.account_login} disconnected`); await onChange(); }
                catch (e) { toast((e as Error).message, true); }
              }}>Disconnect</ActionButton>
            </>
          )}
        </div>
      </header>
      {i.suspended && isToken && (
        <div className="border-b border-border px-5 py-3 text-sm text-amber-700 dark:text-amber-300">
          GitHub no longer accepts this token (expired or revoked). Enter a new token for <b>{i.account_login}</b> in the form above.
        </div>
      )}
      <div className="px-5 py-3">
        {reposLoading ? <div className="py-2 text-sm text-muted">Loading repositories…</div>
          : repos.length === 0 ? (
            <div className="py-2 text-sm text-muted">No repositories yet. Make sure the token can write to this account&apos;s repositories, then click Sync.</div>
          ) : (
            <ul className="divide-y divide-border">
              {repos.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-sm">
                  <div className="flex items-center gap-2">
                    <a href={`https://github.com/${r.full_name}`} target="_blank" rel="noopener noreferrer" className="font-medium hover:text-accent">{r.full_name}</a>
                    <code className="code text-xs">{r.default_branch}</code>
                    {!r.enabled && <Badge dot>disabled</Badge>}
                  </div>
                  <Link href={`/tasks?repo=${r.id}`} className="link text-xs">View tasks →</Link>
                </li>
              ))}
            </ul>
          )}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- explainer
function HowItWorks() {
  const steps = [
    ["Create a token", "On GitHub, create a token that can write to the repositories DevPilot should work on."],
    ["Connect", "Enter your GitHub username or organization and the token above. Its repositories appear here."],
    ["Label an issue", "Add the devpilot label to an issue. DevPilot notices it within about a minute."],
    ["Review the PR", "DevPilot plans, codes, tests and reviews the change, then opens a pull request. It never merges."],
  ];
  return (
    <Card title="How it works">
      <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {steps.map(([title, text], n) => (
          <li key={title} className="rounded-lg bg-surface-2 p-4">
            <div className="flex size-6 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-fg">{n + 1}</div>
            <div className="mt-2 text-sm font-semibold">{title}</div>
            <p className="mt-1 text-xs text-muted">{text}</p>
          </li>
        ))}
      </ol>
      <p className="mt-4 text-xs text-muted">
        Each DevPilot organization uses its own GitHub token, stored encrypted and used only for its own tasks. DevPilot pushes only to its own
        task branches and never merges. Revoke the token on GitHub at any time to cut off access.
      </p>
    </Card>
  );
}
