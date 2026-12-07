"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { RequireOrg } from "@/components/app-shell";
import { useSession } from "@/components/session";
import { TaskTable } from "@/components/tasks";
import { Button, Card, cx, LoadingBlock, PageHeader } from "@/components/ui";
import { get } from "@/lib/api";
import { ACTIVE_STATUSES, type Repository, type Task, type TaskStatus } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const PAGE = 25;
const VIEWS: { key: string; label: string; statuses?: TaskStatus[] }[] = [
  { key: "all", label: "All" },
  { key: "active", label: "In progress", statuses: ["queued", ...ACTIVE_STATUSES] },
  { key: "pr", label: "PR opened", statuses: ["pr_created", "completed"] },
  { key: "attention", label: "Needs attention", statuses: ["needs_human_attention", "failed"] },
  { key: "cancelled", label: "Cancelled", statuses: ["cancelled"] },
];

export default function TasksPage() {
  return <RequireOrg><Suspense fallback={<LoadingBlock />}><Tasks /></Suspense></RequireOrg>;
}

function Tasks() {
  const { orgId } = useSession();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const view = VIEWS.find((v) => v.key === params.get("view")) ?? VIEWS[0];
  const repo = params.get("repo") || "";
  const page = Math.max(0, Number(params.get("page") || 0) | 0);

  const setParam = (changes: Record<string, string | null>) => {
    const p = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(changes)) { if (v) p.set(k, v); else p.delete(k); }
    if (!("page" in changes)) p.delete("page");
    router.replace(`${pathname}${p.size ? `?${p}` : ""}`);
  };

  const repos = useApi((s) => get<Repository[]>("/repositories", { organization_id: orgId }, { signal: s }), [orgId]);
  const tasks = useApi(
    (s) => get<Task[]>("/tasks", {
      organization_id: orgId, repository_id: repo || null, status: view.statuses, limit: PAGE + 1, offset: page * PAGE,
    }, { signal: s }),
    [orgId, view.key, repo, page],
    { pollMs: 10_000 },
  );
  const rows = tasks.data?.slice(0, PAGE);
  const hasNext = (tasks.data?.length ?? 0) > PAGE;

  const onChange = (t: Task) => tasks.setData((cur) => cur?.map((x) => (x.id === t.id ? t : x)));

  return (
    <>
      <PageHeader
        title="Tasks"
        description="Every labeled GitHub issue becomes a task: analyze → plan → implement → test → independent review → pull request."
        actions={<Button onClick={() => tasks.reload()} busy={tasks.loading && !!tasks.data}>Refresh</Button>}
      />

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" className="flex flex-wrap gap-1 rounded-lg bg-surface-2 p-1 text-sm">
          {VIEWS.map((v) => (
            <button
              key={v.key} role="tab" type="button" aria-selected={v.key === view.key}
              onClick={() => setParam({ view: v.key === "all" ? null : v.key })}
              className={cx("rounded-md px-3 py-1.5 font-medium transition", v.key === view.key ? "bg-surface shadow-sm" : "text-muted hover:text-fg")}
            >
              {v.label}
            </button>
          ))}
        </div>
        <select aria-label="Repository" className="input w-auto min-w-56" value={repo} onChange={(e) => setParam({ repo: e.target.value || null })}>
          <option value="">All repositories</option>
          {repos.data?.map((r) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
        </select>
      </div>

      <Card padded={false}>
        <TaskTable tasks={rows} loading={tasks.loading} error={tasks.error} onChange={onChange}
          emptyText={view.key === "all" && !repo ? undefined : "No tasks match these filters."} />
        {(page > 0 || hasNext) && (
          <div className="flex items-center justify-between border-t border-border px-4 py-3 text-sm text-muted">
            <span>Page {page + 1}</span>
            <div className="flex gap-2">
              <Button size="sm" disabled={page === 0} onClick={() => setParam({ page: page > 1 ? String(page - 1) : null })}>← Newer</Button>
              <Button size="sm" disabled={!hasNext} onClick={() => setParam({ page: String(page + 1) })}>Older →</Button>
            </div>
          </div>
        )}
      </Card>
    </>
  );
}
