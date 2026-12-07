"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useToast } from "@/components/feedback";
import { useSession } from "@/components/session";
import { cx } from "@/components/ui";
import { get, post } from "@/lib/api";
import { fmtRelative } from "@/lib/format";
import type { NotificationList } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const ICON: Record<string, string> = { pr_created: "🔀", review_posted: "📝", task_failed: "⛔", task_needs_attention: "⚠️" };

/** Bell with unread count. Checks every 20 s and pops a message when something new arrives. */
export function NotificationBell() {
  const { orgId } = useSession();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const seen = useRef<string | null>(null); // newest notification id already announced
  const list = useApi((s) => get<NotificationList>("/notifications", { organization_id: orgId, limit: 15 }, { signal: s }),
    [orgId], { enabled: !!orgId, pollMs: 20_000 });

  // Announce new arrivals (not the ones already there when the page loaded).
  useEffect(() => {
    const items = list.data?.items ?? [];
    if (!items.length) return;
    if (seen.current === null) { seen.current = items[0].id; return; }
    const fresh = [];
    for (const n of items) { if (n.id === seen.current) break; if (!n.read) fresh.push(n); }
    seen.current = items[0].id;
    fresh.slice(0, 3).forEach((n) => toast(`${ICON[n.kind] ?? "🔔"} ${n.title}`, n.kind === "task_failed"));
  }, [list.data, toast]);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);

  async function markAll() {
    await post("/notifications/read", {}).catch(() => {});
    await list.reload(true);
  }
  async function markOne(id: string) {
    await post("/notifications/read", { ids: [id] }).catch(() => {});
    void list.reload(true);
  }

  if (!orgId) return null;
  const unread = list.data?.unread ?? 0;
  return (
    <div className="relative" ref={box}>
      <button type="button" aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`} aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="relative inline-flex size-9 items-center justify-center rounded-lg border border-border bg-surface text-muted hover:text-fg">
        <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0" />
        </svg>
        {unread > 0 && (
          <span className="absolute -right-1.5 -top-1.5 min-w-5 rounded-full bg-red-500 px-1 text-center text-[11px] font-semibold leading-5 text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-50 mt-2 w-[22rem] max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border bg-surface shadow-xl">
          <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
            <span className="text-sm font-semibold">Notifications</span>
            <div className="flex items-center gap-3 text-xs">
              {unread > 0 && <button type="button" className="link" onClick={markAll}>Mark all read</button>}
              <Link href="/account#notifications" className="text-muted hover:text-fg" onClick={() => setOpen(false)}>Settings</Link>
            </div>
          </div>
          <ul className="max-h-96 divide-y divide-border overflow-y-auto">
            {(list.data?.items ?? []).length === 0 && <li className="px-4 py-8 text-center text-sm text-muted">You&apos;re all caught up.</li>}
            {list.data?.items.map((n) => (
              <li key={n.id}>
                <Link href={n.link ?? "/tasks"} onClick={() => { setOpen(false); if (!n.read) void markOne(n.id); }}
                  className={cx("flex gap-3 px-4 py-3 text-sm hover:bg-surface-2", !n.read && "bg-accent-soft/50")}>
                  <span aria-hidden>{ICON[n.kind] ?? "🔔"}</span>
                  <span className="min-w-0 flex-1">
                    <span className={cx("block truncate", !n.read && "font-semibold")}>{n.title}</span>
                    <span className="block truncate text-xs text-muted">{n.body}</span>
                    <span className="text-[11px] text-muted">{fmtRelative(n.created_at)}</span>
                  </span>
                  {!n.read && <span className="mt-1.5 size-2 shrink-0 rounded-full bg-accent" aria-label="unread" />}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
