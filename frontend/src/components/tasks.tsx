"use client";

import Link from "next/link";
import { post } from "@/lib/api";
import { fmtDate, fmtRelative } from "@/lib/format";
import { ACTIVE_STATUSES, RETRYABLE_STATUSES, type Task } from "@/lib/types";
import { useConfirm, useToast } from "./feedback";
import { useSession } from "./session";
import { ActionButton, ExternalLink, StatusBadge, Table, TableMessage, Td } from "./ui";

export const canCancel = (t: Task) => t.status === "queued" || ACTIVE_STATUSES.includes(t.status);
export const canRetry = (t: Task) => RETRYABLE_STATUSES.includes(t.status);

/** Cancel / retry with confirmation; calls onChange with the updated task. */
export function useTaskActions(onChange: (t: Task) => void) {
  const toast = useToast();
  const confirm = useConfirm();
  return {
    async cancel(t: Task) {
      if (!(await confirm({ title: "Cancel task?", message: `Stop work on #${t.issue_number} "${t.issue_title}"? You can retry it later.`, confirmLabel: "Cancel task" }))) return;
      try { onChange(await post<Task>(`/tasks/${t.id}/cancel`)); toast("Cancellation requested"); }
      catch (e) { toast((e as Error).message, true); }
    },
    async retry(t: Task) {
      try { onChange(await post<Task>(`/tasks/${t.id}/retry`)); toast("Task queued again"); }
      catch (e) { toast((e as Error).message, true); }
    },
  };
}

export function TaskTable({ tasks, loading, error, onChange, compact, emptyText }: {
  tasks?: Task[]; loading?: boolean; error?: Error | null; onChange?: (t: Task) => void; compact?: boolean; emptyText?: string;
}) {
  const { canOperate } = useSession();
  const actions = useTaskActions(onChange ?? (() => {}));
  const showActions = !compact && canOperate && !!onChange;
  const cols = showActions ? 5 : 4;
  return (
    <Table head={["Issue", "Status", compact ? "Updated" : "Created", "Pull request", ...(showActions ? [""] : [])]}>
      <TableMessage cols={cols} loading={loading && !tasks} error={!tasks ? error : null} empty={tasks?.length === 0}>
        {emptyText ?? "No tasks yet. Add the trigger label to a GitHub issue to start one."}
      </TableMessage>
      {tasks?.map((t) => (
        <tr key={t.id} className="hover:bg-surface-2/60">
          <Td className="max-w-md">
            <Link href={`/tasks/${t.id}`} className="block min-w-0">
              <div className="truncate font-medium hover:text-accent">{t.issue_title || "(untitled issue)"}</div>
              <div className="truncate text-xs text-muted">
                {t.kind === "pr_review" && <span className="mr-1.5 rounded bg-accent-soft px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-accent">PR review</span>}
                {t.repository} #{t.issue_number}
              </div>
            </Link>
          </Td>
          <Td>
            <StatusBadge status={t.status} />
            {t.repair_attempt > 0 && <span className="ml-2 text-xs text-muted">repair {t.repair_attempt}</span>}
          </Td>
          <Td className="whitespace-nowrap text-muted"><span title={fmtDate(t.created_at)}>{fmtRelative(compact ? t.completed_at ?? t.created_at : t.created_at)}</span></Td>
          <Td>{t.pr_url ? <ExternalLink href={t.pr_url}>View PR ↗</ExternalLink> : <span className="text-muted">—</span>}</Td>
          {showActions && (
            <Td className="text-right">
              <div className="flex justify-end gap-1.5">
                {canCancel(t) && <ActionButton size="sm" variant="danger" onAction={() => actions.cancel(t)}>Cancel</ActionButton>}
                {canRetry(t) && <ActionButton size="sm" onAction={() => actions.retry(t)}>Retry</ActionButton>}
              </div>
            </Td>
          )}
        </tr>
      ))}
    </Table>
  );
}
