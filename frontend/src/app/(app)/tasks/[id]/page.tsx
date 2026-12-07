"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { canCancel, canRetry, useTaskActions } from "@/components/tasks";
import { useSession } from "@/components/session";
import {
  ActionButton, Alert, Badge, Card, cx, ErrorBlock, ExternalLink, LoadingBlock, StatusBadge, Table, TableMessage, Td, type Tone,
} from "@/components/ui";
import { ApiError, get } from "@/lib/api";
import { fmtDate, fmtDuration, humanize, shortSha } from "@/lib/format";
import { ACTIVE_STATUSES, type Task, type TaskEvent, type TaskStatus } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const STAGES: { key: string; label: string; statuses: TaskStatus[] }[] = [
  { key: "queued", label: "Queued", statuses: ["queued"] },
  { key: "analyzing", label: "Analyze", statuses: ["running", "analyzing"] },
  { key: "planning", label: "Plan", statuses: ["planning"] },
  { key: "implementing", label: "Implement", statuses: ["implementing", "repairing"] },
  { key: "testing", label: "Test", statuses: ["testing"] },
  { key: "reviewing", label: "Review", statuses: ["reviewing"] },
  { key: "pr", label: "Pull request", statuses: ["pr_created", "completed"] },
];
const stageOf = (s: string) => STAGES.findIndex((st) => st.statuses.includes(s as TaskStatus));

export default function TaskDetailPage() {
  const { id } = useParams<{ id: string }>();
  const [live, setLive] = useState(true);
  const task = useApi((s) => get<Task>(`/tasks/${id}`, undefined, { signal: s }), [id], { pollMs: live ? 5000 : false });
  const events = useApi((s) => get<TaskEvent[]>(`/tasks/${id}/events`, undefined, { signal: s }), [id], { pollMs: live ? 5000 : false });

  const t = task.data;
  const isLive = !!t && (t.status === "queued" || ACTIVE_STATUSES.includes(t.status));
  if (t && live !== isLive) setLive(isLive);

  const onChange = (nt: Task) => { task.setData(nt); events.reload(true); setLive(true); };
  const actions = useTaskActions(onChange);
  const { canOperate } = useSession();

  if (task.error instanceof ApiError && task.error.status === 404) {
    return <Alert tone="bad" title="Task not found">It doesn&apos;t exist or belongs to an organization you&apos;re not in. <Link href="/tasks" className="underline">Back to tasks</Link></Alert>;
  }
  if (task.error && !t) return <ErrorBlock error={task.error} onRetry={() => task.reload()} />;
  if (!t) return <LoadingBlock />;

  // For stopped tasks, show how far the pipeline got (last status before the stop).
  let reached = stageOf(t.status);
  if (reached < 0) {
    const prior = [...(events.data ?? [])].reverse().find((e) => e.event_type === "status_changed" && stageOf(String(e.metadata.to)) >= 0);
    reached = prior ? stageOf(String(prior.metadata.to)) : 0;
  }
  const stopped = ["failed", "cancelled", "needs_human_attention"].includes(t.status);
  const done = t.status === "completed" || t.status === "pr_created";
  const s = t.summary;

  return (
    <div className="space-y-6">
      <div>
        <Link href="/tasks" className="text-sm text-muted hover:text-fg">← Tasks</Link>
        <div className="mt-2 flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-tight">{t.issue_title || "(untitled issue)"}</h1>
            <div className="mt-1.5 flex flex-wrap items-center gap-2 text-sm text-muted">
              <StatusBadge status={t.status} />
              {t.kind === "pr_review" && <Badge tone="info">PR review</Badge>}
              <span>{t.repository} #{t.issue_number}</span>
              {t.requested_by && <><span>·</span><span>by {t.requested_by}</span></>}
              <span>·</span>
              <span>created {fmtDate(t.created_at)}</span>
              {isLive && <Badge tone="active" dot pulse>live</Badge>}
            </div>
          </div>
          <div className="flex gap-2">
            {t.kind === "pr_review" && t.summary.review_url && (
              <a href={t.summary.review_url} target="_blank" rel="noopener noreferrer"
                className="inline-flex h-9 items-center rounded-md bg-accent px-3.5 text-sm font-medium text-accent-fg hover:opacity-90">
                Open review on GitHub ↗
              </a>
            )}
            {t.pr_url && (
              <a href={t.pr_url} target="_blank" rel="noopener noreferrer"
                className={t.kind === "pr_review" && t.summary.review_url
                  ? "inline-flex h-9 items-center rounded-md border border-border bg-surface px-3.5 text-sm font-medium hover:bg-surface-2"
                  : "inline-flex h-9 items-center rounded-md bg-accent px-3.5 text-sm font-medium text-accent-fg hover:opacity-90"}>
                Open pull request ↗
              </a>
            )}
            {canOperate && canCancel(t) && <ActionButton variant="danger" onAction={() => actions.cancel(t)}>Cancel</ActionButton>}
            {canOperate && canRetry(t) && <ActionButton onAction={() => actions.retry(t)}>Retry</ActionButton>}
          </div>
        </div>
      </div>

      {/* pipeline */}
      <Card>
        <ol className="grid grid-cols-7 gap-1">
          {STAGES.map((st, i) => {
            const state = done || i < reached ? "done" : i === reached ? (stopped ? "stopped" : "current") : "todo";
            return (
              <li key={st.key} className="flex flex-col items-center gap-2 text-center">
                <div className={cx("h-1.5 w-full rounded-full",
                  state === "done" ? "bg-emerald-500" : state === "current" ? "animate-pulse bg-blue-500" : state === "stopped" ? "bg-red-500" : "bg-surface-2")} />
                <span className={cx("text-xs", state === "todo" ? "text-muted" : "font-medium")}>{st.label}</span>
              </li>
            );
          })}
        </ol>
      </Card>

      {t.status_reason && (
        <Alert tone={stopped ? (t.status === "cancelled" ? "info" : "bad") : done ? "ok" : "info"} title={stopped ? "Why it stopped" : "Status"}>
          {t.status_reason}
        </Alert>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          {s.final_report && (
            <Card title="Final report">
              <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-relaxed">{s.final_report}</pre>
            </Card>
          )}

          {s.test_results && s.test_results.length > 0 && (
            <Card title="Validation" description="Checks run inside the isolated sandbox." padded={false}>
              <Table head={["Check", "Command", "Outcome", "Time"]}>
                {s.test_results.map((r, i) => (
                  <tr key={i}>
                    <Td className="font-medium">{r.kind}</Td>
                    <Td><code className="code break-all">{r.command?.join(" ") || "—"}</code></Td>
                    <Td><Badge tone={OUTCOME_TONE[r.outcome] ?? "neutral"} dot>{humanize(r.outcome)}{r.exit_code != null && r.outcome !== "passed" ? ` (exit ${r.exit_code})` : ""}</Badge></Td>
                    <Td className="whitespace-nowrap text-muted">{r.duration_seconds != null ? `${r.duration_seconds.toFixed(1)}s` : "—"}</Td>
                  </tr>
                ))}
              </Table>
            </Card>
          )}

          {s.review && (
            <Card
              title="Independent review"
              actions={<Badge tone={s.review.verdict === "approve" ? "ok" : "bad"} dot>{s.review.verdict === "approve" ? "Approved" : "Changes requested"}</Badge>}
            >
              <p className="text-sm">{s.review.summary}</p>
              {!s.review.issue_addressed && <p className="mt-2 text-sm text-amber-700 dark:text-amber-300">The reviewer judged that the patch does not fully address the issue.</p>}
              {s.review.findings.length > 0 && (
                <ul className="mt-4 divide-y divide-border rounded-lg border border-border">
                  {s.review.findings.map((f, i) => (
                    <li key={i} className="p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={SEVERITY_TONE[f.severity]}>{f.severity}</Badge>
                        <Badge>{humanize(f.category)}</Badge>
                        {f.path && <code className="code">{f.path}{f.line_start ? `:${f.line_start}${f.line_end > f.line_start ? `-${f.line_end}` : ""}` : ""}</code>}
                        {f.source === "deterministic" && <span className="text-xs text-muted">policy check</span>}
                      </div>
                      <p className="mt-1.5">{f.message}</p>
                      {f.suggestion && <p className="mt-1 text-muted">Suggestion: {f.suggestion}</p>}
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}

          <Card title="Timeline" padded={false}>
            <Table head={["When", "Event", "Details"]}>
              <TableMessage cols={3} loading={events.loading && !events.data} error={events.error} empty={events.data?.length === 0} />
              {events.data?.map((e) => <EventRow key={e.id} e={e} />)}
            </Table>
          </Card>
        </div>

        <div className="space-y-6">
          <Card title="Details">
            <dl className="space-y-3 text-sm">
              <Row k="Repository" v={t.repository} />
              <Row k={t.kind === "pr_review" ? "Pull request" : "Issue"}
                v={t.issue_url ? <a href={t.issue_url} target="_blank" rel="noopener noreferrer" className="link">#{t.issue_number} ↗</a> : `#${t.issue_number}`} />
              <Row k="Branch" v={t.branch_name ? <code className="code break-all">{t.branch_name}</code> : "—"} />
              <Row k="Base commit" v={<code className="code">{shortSha(t.base_sha)}</code>} />
              <Row k="Head commit" v={<code className="code">{shortSha(t.head_sha)}</code>} />
              <Row k="Repair attempts" v={t.repair_attempt} />
              <Row k="Created" v={fmtDate(t.created_at)} />
              <Row k="Finished" v={fmtDate(t.completed_at)} />
              <Row k="Duration" v={fmtDuration(t.created_at, t.completed_at)} />
              {t.pr_url && <Row k="Pull request" v={<ExternalLink href={t.pr_url}>{t.pr_url.replace(/^https:\/\/github\.com\//, "")}</ExternalLink>} />}
            </dl>
          </Card>

          {s.changed_files && s.changed_files.length > 0 && (
            <Card title="Changed files" description={s.diff_stats ? `${s.diff_stats.files} files · +${s.diff_stats.added} / −${s.diff_stats.removed}` : undefined}>
              <ul className="space-y-1">
                {s.changed_files.map((f) => <li key={f}><code className="code break-all">{f}</code></li>)}
              </ul>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}

const OUTCOME_TONE: Record<string, Tone> = { passed: "ok", failed: "bad", error: "bad", timeout: "bad", not_configured: "neutral", skipped: "neutral" };
const SEVERITY_TONE: Record<string, Tone> = { blocking: "bad", major: "warn", minor: "info", info: "neutral" };

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="shrink-0 text-muted">{k}</dt>
      <dd className="min-w-0 text-right">{v}</dd>
    </div>
  );
}

function EventRow({ e }: { e: TaskEvent }) {
  const [open, setOpen] = useState(false);
  const meta = Object.keys(e.metadata ?? {}).length > 0;
  const transition = e.event_type === "status_changed" && e.metadata.to;
  return (
    <>
      <tr className={meta ? "cursor-pointer hover:bg-surface-2/60" : ""} onClick={() => meta && setOpen(!open)}>
        <Td className="whitespace-nowrap text-xs text-muted">{fmtDate(e.created_at)}</Td>
        <Td className="whitespace-nowrap">
          {transition ? <span className="text-sm">→ <StatusBadge status={e.metadata.to as TaskStatus} /></span> : <code className="code">{e.event_type}</code>}
        </Td>
        <Td className="text-sm">
          <span className="break-words">{e.message || (transition ? "" : "—")}</span>
          {meta && <span className="ml-2 text-xs text-muted">{open ? "▾ hide" : "▸ details"}</span>}
        </Td>
      </tr>
      {open && (
        <tr>
          <Td colSpan={3} className="bg-surface-2/50">
            <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words font-mono text-xs">{JSON.stringify(e.metadata, null, 2)}</pre>
          </Td>
        </tr>
      )}
    </>
  );
}
