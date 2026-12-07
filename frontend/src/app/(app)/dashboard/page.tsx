"use client";

import Link from "next/link";
import { RequireOrg } from "@/components/app-shell";
import { useSession } from "@/components/session";
import { TaskTable } from "@/components/tasks";
import { Alert, Button, Card, PageHeader, Stat } from "@/components/ui";
import { get } from "@/lib/api";
import { fmtCompact, fmtUsd } from "@/lib/format";
import { ACTIVE_STATUSES, type Credential, type Repository, type Task, type Usage } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const WINDOW = 100;

export default function OverviewPage() {
  return <RequireOrg><Overview /></RequireOrg>;
}

function Overview() {
  const { orgId, isAdmin, me, org } = useSession();
  const tasks = useApi((s) => get<Task[]>("/tasks", { organization_id: orgId, limit: WINDOW }, { signal: s }), [orgId], { pollMs: 15_000 });
  const repos = useApi((s) => get<Repository[]>("/repositories", { organization_id: orgId }, { signal: s }), [orgId]);
  const since = new Date(Date.now() - 30 * 86400_000).toISOString().slice(0, 10);
  const usage = useApi((s) => get<Usage>(`/organizations/${orgId}/usage`, { since }, { signal: s }), [orgId], { enabled: isAdmin });
  const creds = useApi((s) => get<Credential[]>(`/organizations/${orgId}/credentials`, undefined, { signal: s }), [orgId], { enabled: isAdmin });

  const list = tasks.data ?? [];
  const active = list.filter((t) => t.status === "queued" || ACTIVE_STATUSES.includes(t.status)).length;
  const attention = list.filter((t) => t.status === "needs_human_attention" || t.status === "failed").length;
  const prs = list.filter((t) => t.pr_url).length;
  const missingKeys = (creds.data ?? []).filter((c) => c.required_by_routing && !c.effective_source);
  const dash = (v: number | undefined, loading: boolean) => (loading ? "…" : v ?? "—");

  return (
    <>
      <PageHeader
        title={`Welcome${me?.display_name ? `, ${me.display_name.split(" ")[0]}` : ""}`}
        description={<>Activity for <b className="text-fg">{org?.name}</b>. This page refreshes automatically.</>}
        actions={<Link href="/tasks"><Button>All tasks</Button></Link>}
      />

      <div className="space-y-6">
        {missingKeys.length > 0 && (
          <Alert tone="bad" title="Tasks will stop: model key missing">
            Model routing uses {missingKeys.map((c) => c.provider).join(", ")} but no key is configured.{" "}
            <Link href="/credentials" className="font-medium underline">Add a key</Link> or <Link href="/routing" className="font-medium underline">change routing</Link>.
          </Alert>
        )}
        {repos.data?.length === 0 && (
          <Alert tone="info" title="No repositories connected yet">
            Install the DevPilot GitHub App on a repository, then add the trigger label to an issue. Tasks appear here within seconds.
          </Alert>
        )}

        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Stat label="In progress" value={dash(active, tasks.loading)} sub={`of last ${WINDOW} tasks`} href="/tasks?view=active" />
          <Stat label="Pull requests opened" value={dash(prs, tasks.loading)} sub="awaiting human review" href="/tasks?view=pr" />
          <Stat label="Needs attention" value={dash(attention, tasks.loading)} sub="failed or stopped" href="/tasks?view=attention" />
          {isAdmin ? (
            <Stat label="Cost · 30 days" value={usage.data ? fmtUsd(usage.data.total.cost_usd) : usage.loading ? "…" : "—"}
              sub={usage.data ? `${fmtCompact(usage.data.total.input_tokens + usage.data.total.output_tokens)} tokens` : undefined} href="/usage" />
          ) : (
            <Stat label="Repositories" value={dash(repos.data?.length, repos.loading)} sub="connected" href="/repositories" />
          )}
        </div>

        <Card title="Recent tasks" padded={false} actions={<Link href="/tasks" className="link text-sm">View all →</Link>}>
          <TaskTable tasks={tasks.data?.slice(0, 8)} loading={tasks.loading} error={tasks.error} compact />
        </Card>
      </div>
    </>
  );
}
