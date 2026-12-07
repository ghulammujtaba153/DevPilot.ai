"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { RequireOrg } from "@/components/app-shell";
import { useToast } from "@/components/feedback";
import { GitHubMark } from "@/components/github-mark";
import { useSession } from "@/components/session";
import { ActionButton, Alert, Badge, Button, Card, cx, ErrorBlock, Field, LoadingBlock, PageHeader, Table, TableMessage, Td } from "@/components/ui";
import { api, get, post } from "@/lib/api";
import { fmtRelative } from "@/lib/format";
import type { GhItem, RepoSettings } from "@/lib/types";
import { useApi } from "@/lib/use-api";

type Tab = "run" | "review" | "settings";

export default function RepositoryPage() {
  return <RequireOrg><RepositoryView /></RequireOrg>;
}

function RepositoryView() {
  const { id } = useParams<{ id: string }>();
  const { isAdmin, canOperate } = useSession();
  const [tab, setTab] = useState<Tab>("run");
  const s = useApi((sig) => get<RepoSettings>(`/repositories/${id}/settings`, undefined, { signal: sig }), [id]);

  useEffect(() => {
    const h = window.location.hash.slice(1);
    if (h === "run" || h === "review" || h === "settings") setTab(h);
  }, []);
  const choose = (t: Tab) => { setTab(t); window.history.replaceState(null, "", `#${t}`); };

  if (s.error && !s.data) return <ErrorBlock error={s.error} onRetry={() => s.reload()} />;
  if (!s.data) return <LoadingBlock />;
  const r = s.data;

  const tabs: [Tab, string][] = [["run", "Run DevPilot"], ["review", "Review a pull request"], ["settings", "Settings"]];
  return (
    <>
      <div className="mb-2 text-sm"><Link href="/repositories" className="link">← Repositories</Link></div>
      <PageHeader
        title={r.full_name}
        description={<>Default branch <code className="code">{r.default_branch}</code> · trigger label <code className="code">{r.trigger_label}</code> · <Link href={tab === "settings" ? "/help#repo-settings" : "/help#using"} className="link">Help</Link></>}
        actions={
          <div className="flex items-center gap-2">
            {r.enabled ? <Badge tone="ok" dot>enabled</Badge> : <Badge tone="warn" dot>disabled</Badge>}
            <a href={`https://github.com/${r.full_name}`} target="_blank" rel="noopener noreferrer"
              className="inline-flex h-9 items-center gap-2 rounded-md border border-border bg-surface px-3 text-sm font-medium hover:bg-surface-2">
              <GitHubMark /> Open on GitHub ↗
            </a>
          </div>
        }
      />
      {!r.enabled && (
        <div className="mb-4"><Alert tone="warn" title="This repository is disabled">DevPilot won&apos;t start new work here. {isAdmin && "Enable it in Settings."}</Alert></div>
      )}

      <div role="tablist" className="mb-5 flex gap-1 border-b border-border">
        {tabs.map(([t, label]) => (
          <button key={t} role="tab" type="button" aria-selected={tab === t} onClick={() => choose(t)}
            className={cx("-mb-px border-b-2 px-3 py-2 text-sm font-medium transition",
              tab === t ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg")}>
            {label}
          </button>
        ))}
      </div>

      {tab === "run" && <RunPanel repoId={id} settings={r} canRun={canOperate && r.enabled} />}
      {tab === "review" && <ReviewPanel repoId={id} settings={r} canRun={canOperate && r.enabled} />}
      {tab === "settings" && <SettingsPanel repoId={id} settings={r} editable={isAdmin} onSaved={(v) => s.setData(v)} />}
    </>
  );
}

function Labels({ labels }: { labels: string[] }) {
  return <>{labels.slice(0, 4).map((l) => <span key={l} className="ml-1.5 rounded-full bg-surface-2 px-2 py-0.5 text-[11px] text-muted">{l}</span>)}</>;
}

// ---------------------------------------------------------------- run on an issue
function RunPanel({ repoId, settings, canRun }: { repoId: string; settings: RepoSettings; canRun: boolean }) {
  const router = useRouter();
  const toast = useToast();
  const issues = useApi((s) => get<GhItem[]>(`/repositories/${repoId}/issues`, undefined, { signal: s }), [repoId], { enabled: canRun });
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);

  async function start(payload: object) {
    const r = await post<{ task_id: string; issue_number: number }>(`/repositories/${repoId}/tasks`, payload);
    toast(`DevPilot started on #${r.issue_number}`);
    router.push(`/tasks/${r.task_id}`);
  }
  async function onNew(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    try { await start({ title, body }); } catch (err) { toast((err as Error).message, true); } finally { setBusy(false); }
  }

  if (!canRun) {
    return <Alert tone="info">{settings.enabled ? "Viewers can't start tasks. Ask a member or admin." : "Enable this repository in Settings to run DevPilot."}</Alert>;
  }
  return (
    <div className="space-y-6">
      <Card title="Pick an open issue" padded={false}
        description={<>No label needed. (On GitHub you can also add the <code className="code">{settings.trigger_label}</code> label to an issue.)</>}>
        <Table head={["Issue", "Author", "Updated", ""]}>
          <TableMessage cols={4} loading={issues.loading && !issues.data} error={issues.error} empty={issues.data?.length === 0}>
            No open issues. Describe a new one below.
          </TableMessage>
          {issues.data?.map((i) => (
            <tr key={i.number}>
              <Td>
                <a href={i.url ?? "#"} target="_blank" rel="noopener noreferrer" className="font-medium hover:text-accent">#{i.number} {i.title}</a>
                <Labels labels={i.labels} />
              </Td>
              <Td className="text-muted">{i.author}</Td>
              <Td className="text-muted">{fmtRelative(i.updated_at)}</Td>
              <Td className="text-right">
                <ActionButton size="sm" variant="primary" onAction={async () => {
                  try { await start({ issue_number: i.number }); } catch (err) { toast((err as Error).message, true); }
                }}>Run DevPilot</ActionButton>
              </Td>
            </tr>
          ))}
        </Table>
      </Card>

      <Card title="Or describe a new issue" description="DevPilot creates the issue on GitHub, then works on it and opens a pull request.">
        <form onSubmit={onNew} className="space-y-4">
          <Field label="Title" htmlFor="ni-title">
            <input id="ni-title" className="input" required maxLength={256} value={title} onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Cart total should round to 2 decimals" />
          </Field>
          <Field label="Details" htmlFor="ni-body" hint={<>What&apos;s wrong or what you want, the expected behaviour, and files involved. One change per issue. <Link href="/help#using" className="link">Tips for good issues</Link></>}>
            <textarea id="ni-body" className="input min-h-32" maxLength={20000} value={body} onChange={(e) => setBody(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" busy={busy} disabled={!title.trim()}>Create issue &amp; run DevPilot</Button>
        </form>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- review a pull request
function ReviewPanel({ repoId, settings, canRun }: { repoId: string; settings: RepoSettings; canRun: boolean }) {
  const router = useRouter();
  const toast = useToast();
  const enabled = canRun && settings.pr_reviews_enabled;
  const pulls = useApi((s) => get<GhItem[]>(`/repositories/${repoId}/pulls`, undefined, { signal: s }), [repoId], { enabled });

  if (!settings.pr_reviews_enabled) return <Alert tone="info">Pull request reviews are turned off for this repository. An admin can turn them on in Settings.</Alert>;
  if (!canRun) return <Alert tone="info">{settings.enabled ? "Viewers can't start reviews." : "Enable this repository in Settings first."}</Alert>;
  return (
    <Card title="Open pull requests" padded={false}
      description={<>DevPilot reads the diff and posts a <b>comment-only</b> review on GitHub, with inline comments where it can. It never approves or merges.
        On GitHub you can also add the <code className="code">{settings.review_label}</code> label to a pull request.</>}>
      <Table head={["Pull request", "Branches", "Updated", ""]}>
        <TableMessage cols={4} loading={pulls.loading && !pulls.data} error={pulls.error} empty={pulls.data?.length === 0}>
          No open pull requests.
        </TableMessage>
        {pulls.data?.map((p) => (
          <tr key={p.number}>
            <Td>
              <a href={p.url ?? "#"} target="_blank" rel="noopener noreferrer" className="font-medium hover:text-accent">#{p.number} {p.title}</a>
              {p.draft && <span className="ml-1.5"><Badge>draft</Badge></span>}
              <div className="text-xs text-muted">by {p.author}</div>
            </Td>
            <Td><code className="code text-xs">{p.head}</code> → <code className="code text-xs">{p.base}</code></Td>
            <Td className="text-muted">{fmtRelative(p.updated_at)}</Td>
            <Td className="text-right">
              <ActionButton size="sm" variant="primary" onAction={async () => {
                try {
                  const r = await post<{ task_id: string }>(`/repositories/${repoId}/reviews`, { pr_number: p.number });
                  toast(`Reviewing PR #${p.number}`);
                  router.push(`/tasks/${r.task_id}`);
                } catch (err) { toast((err as Error).message, true); }
              }}>Review</ActionButton>
            </Td>
          </tr>
        ))}
      </Table>
    </Card>
  );
}

// ---------------------------------------------------------------- settings
function SettingsPanel({ repoId, settings, editable, onSaved }: {
  repoId: string; settings: RepoSettings; editable: boolean; onSaved: (s: RepoSettings) => void;
}) {
  const toast = useToast();
  const [v, setV] = useState(() => ({
    enabled: settings.enabled, trigger_label: settings.trigger_label, review_label: settings.review_label,
    pr_reviews_enabled: settings.pr_reviews_enabled, test: settings.commands.test ?? "", lint: settings.commands.lint ?? "",
    typecheck: settings.commands.typecheck ?? "", protected_paths: settings.protected_paths.join("\n"),
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = <K extends keyof typeof v>(k: K, val: (typeof v)[K]) => setV((o) => ({ ...o, [k]: val }));

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api<RepoSettings>("PATCH", `/repositories/${repoId}/settings`, {
        enabled: v.enabled, trigger_label: v.trigger_label, review_label: v.review_label, pr_reviews_enabled: v.pr_reviews_enabled,
        commands: { test: v.test, lint: v.lint, typecheck: v.typecheck },
        protected_paths: v.protected_paths.split("\n").map((x) => x.trim()).filter(Boolean),
      });
      onSaved(r);
      toast("Settings saved");
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }

  const dis = !editable;
  return (
    <form onSubmit={save} className="space-y-6">
      {!editable && <Alert tone="info">Only admins and owners can change repository settings.</Alert>}
      <Card title="General">
        <div className="space-y-4">
          <label className="flex items-start gap-3">
            <input type="checkbox" className="mt-1 size-4 accent-[var(--color-accent)]" checked={v.enabled} disabled={dis} onChange={(e) => set("enabled", e.target.checked)} />
            <span><span className="text-sm font-medium">DevPilot is enabled for this repository</span>
              <span className="hint block">When off, labels are ignored and running tasks stop at their next step.</span></span>
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Trigger label (issues)" htmlFor="s-trig" hint={`Default: ${settings.default_trigger_label}. Leave empty to use the default.`}>
              <input id="s-trig" className="input" maxLength={50} value={v.trigger_label} disabled={dis} onChange={(e) => set("trigger_label", e.target.value)} />
            </Field>
            <Field label="Review label (pull requests)" htmlFor="s-rev" hint="Default: devpilot-review.">
              <input id="s-rev" className="input" maxLength={50} value={v.review_label} disabled={dis || !v.pr_reviews_enabled} onChange={(e) => set("review_label", e.target.value)} />
            </Field>
          </div>
          <label className="flex items-start gap-3">
            <input type="checkbox" className="mt-1 size-4 accent-[var(--color-accent)]" checked={v.pr_reviews_enabled} disabled={dis} onChange={(e) => set("pr_reviews_enabled", e.target.checked)} />
            <span><span className="text-sm font-medium">Allow pull request reviews</span>
              <span className="hint block">From the dashboard, or by adding the review label to a pull request on GitHub.</span></span>
          </label>
        </div>
      </Card>

      <Card title="Check commands" description="Leave empty to let DevPilot detect them. Commands run in the sandbox and must use an allowed tool (python, pytest, ruff, npm, npx, pnpm, yarn, go, cargo, make…).">
        <div className="grid gap-4 sm:grid-cols-3">
          {(["test", "lint", "typecheck"] as const).map((k) => (
            <Field key={k} label={k === "typecheck" ? "Type check" : k[0].toUpperCase() + k.slice(1)} htmlFor={`s-${k}`}>
              <input id={`s-${k}`} className="input font-mono text-xs" placeholder="auto-detect" value={v[k]} disabled={dis}
                onChange={(e) => set(k, e.target.value)} spellCheck={false} />
            </Field>
          ))}
        </div>
      </Card>

      <Card title="Protected paths" description="DevPilot will never change files under these paths in this repository. They are added to the platform's list below, which can't be removed.">
        <div className="grid gap-4 lg:grid-cols-2">
          <Field label="Extra protected paths (one per line)" htmlFor="s-pp" hint="e.g. migrations/ or config/production.yml">
            <textarea id="s-pp" className="input min-h-32 font-mono text-xs" value={v.protected_paths} disabled={dis}
              onChange={(e) => set("protected_paths", e.target.value)} spellCheck={false} />
          </Field>
          <div>
            <div className="label">Always protected</div>
            <div className="flex flex-wrap gap-1.5">
              {settings.platform_protected_paths.map((p) => <code key={p} className="code text-xs">{p}</code>)}
            </div>
          </div>
        </div>
      </Card>

      {error && <Alert tone="bad" title="Could not save">{error}</Alert>}
      {editable && <Button type="submit" variant="primary" busy={busy}>Save settings</Button>}
    </form>
  );
}
