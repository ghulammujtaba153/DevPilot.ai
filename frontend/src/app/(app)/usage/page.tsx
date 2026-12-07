"use client";

import Link from "next/link";
import { useState } from "react";
import { RequireOrg } from "@/components/app-shell";
import { useSession } from "@/components/session";
import { Card, ErrorBlock, LoadingBlock, PageHeader, Stat, Table, TableMessage, Td } from "@/components/ui";
import { get } from "@/lib/api";
import { fmtCompact, fmtNumber, fmtSeconds, fmtUsd } from "@/lib/format";
import type { Usage, UsageNumbers } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const PERIODS = [
  { key: "7", label: "Last 7 days", days: 7 },
  { key: "30", label: "Last 30 days", days: 30 },
  { key: "90", label: "Last 90 days", days: 90 },
  { key: "all", label: "All time", days: 0 },
];

export default function UsagePage() {
  return <RequireOrg admin><UsageView /></RequireOrg>;
}

function UsageView() {
  const { orgId } = useSession();
  const [period, setPeriod] = useState("30");
  const days = PERIODS.find((p) => p.key === period)!.days;
  const since = days ? new Date(Date.now() - days * 86400_000).toISOString() : null;
  const usage = useApi((s) => get<Usage>(`/organizations/${orgId}/usage`, { since }, { signal: s }), [orgId, period]);
  const u = usage.data;

  return (
    <>
      <PageHeader
        title="Usage & cost"
        description="Model tokens and sandbox time consumed by this organization. Costs are estimates from list prices; check your provider's billing for exact amounts."
        actions={
          <select aria-label="Period" className="input w-auto" value={period} onChange={(e) => setPeriod(e.target.value)}>
            {PERIODS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
          </select>
        }
      />
      {usage.error && !u ? <ErrorBlock error={usage.error} onRetry={() => usage.reload()} /> : !u ? <LoadingBlock /> : (
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat label="Estimated cost" value={fmtUsd(u.total.cost_usd)} />
            <Stat label="Tasks" value={fmtNumber(u.total.tasks)} sub={u.total.tasks ? `${fmtUsd(u.total.cost_usd / u.total.tasks)} per task` : undefined} />
            <Stat label="Tokens" value={fmtCompact(u.total.input_tokens + u.total.output_tokens)} sub={`${fmtCompact(u.total.input_tokens)} in · ${fmtCompact(u.total.output_tokens)} out`} />
            <Stat label="Sandbox time" value={fmtSeconds(u.total.execution_seconds)} />
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card title="By model" padded={false}>
              <Breakdown
                rows={u.by_model.map((r) => ({ key: `${r.provider}:${r.model}`, label: <code className="code">{r.provider ? `${r.provider}:` : ""}{r.model}</code>, n: r }))}
                total={u.total.cost_usd}
              />
            </Card>
            <Card title="By repository" padded={false}>
              <Breakdown
                rows={u.by_repository.map((r) => ({ key: r.repository_id, label: <span className="font-medium">{r.repository ?? "(removed repository)"}</span>, n: r }))}
                total={u.total.cost_usd}
              />
            </Card>
          </div>

          <Card title="Most expensive tasks" padded={false}>
            <Table head={["Task", "Tokens", "Sandbox", "Cost"]}>
              <TableMessage cols={4} empty={u.by_task.length === 0}>No usage in this period.</TableMessage>
              {[...u.by_task].sort((a, b) => b.cost_usd - a.cost_usd).slice(0, 10).map((r) => (
                <tr key={r.task_id}>
                  <Td><Link href={`/tasks/${r.task_id}`} className="link font-mono text-xs">{r.task_id.slice(0, 8)}…</Link></Td>
                  <Td className="tabular-nums">{fmtCompact(r.input_tokens + r.output_tokens)}</Td>
                  <Td className="tabular-nums">{fmtSeconds(r.execution_seconds)}</Td>
                  <Td className="tabular-nums font-medium">{fmtUsd(r.cost_usd)}</Td>
                </tr>
              ))}
            </Table>
          </Card>
        </div>
      )}
    </>
  );
}

function Breakdown({ rows, total }: { rows: { key: string; label: React.ReactNode; n: UsageNumbers }[]; total: number }) {
  const sorted = [...rows].sort((a, b) => b.n.cost_usd - a.n.cost_usd || (b.n.input_tokens + b.n.output_tokens) - (a.n.input_tokens + a.n.output_tokens));
  return (
    <Table head={["", "Tokens", "Cost"]}>
      <TableMessage cols={3} empty={rows.length === 0}>No usage in this period.</TableMessage>
      {sorted.map((r) => (
        <tr key={r.key}>
          <Td className="min-w-48">
            {r.label}
            <div className="mt-1.5 h-1.5 w-full rounded-full bg-surface-2">
              <div className="h-1.5 rounded-full bg-accent" style={{ width: `${total > 0 ? Math.max(2, (r.n.cost_usd / total) * 100) : 0}%` }} />
            </div>
          </Td>
          <Td className="whitespace-nowrap tabular-nums text-muted">{fmtCompact(r.n.input_tokens)} / {fmtCompact(r.n.output_tokens)}</Td>
          <Td className="tabular-nums font-medium">{fmtUsd(r.n.cost_usd)}</Td>
        </tr>
      ))}
    </Table>
  );
}
