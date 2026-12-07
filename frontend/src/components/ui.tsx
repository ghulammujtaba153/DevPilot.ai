"use client";

import Link from "next/link";
import { type ButtonHTMLAttributes, type ReactNode, useState } from "react";
import type { Role, TaskStatus } from "@/lib/types";
import { humanize } from "@/lib/format";

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(" ");

// ---------------------------------------------------------------- buttons
type Variant = "primary" | "secondary" | "danger" | "ghost";
const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-accent-fg hover:opacity-90 border-transparent",
  secondary: "bg-surface text-fg border-border hover:bg-surface-2",
  danger: "bg-surface text-red-600 dark:text-red-400 border-red-200 dark:border-red-900/60 hover:bg-red-50 dark:hover:bg-red-950/40",
  ghost: "bg-transparent text-muted border-transparent hover:bg-surface-2 hover:text-fg",
};

export function Button({
  variant = "secondary", size = "md", busy, className, children, disabled, ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: "sm" | "md"; busy?: boolean }) {
  return (
    <button
      type="button"
      {...rest}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-md border font-medium transition disabled:cursor-not-allowed disabled:opacity-60",
        size === "sm" ? "h-8 px-2.5 text-xs" : "h-9 px-3.5 text-sm",
        VARIANTS[variant], className,
      )}
    >
      {busy && <Spinner className="size-3.5" />}
      {children}
    </button>
  );
}

/** A button whose async onClick shows a spinner and can't be double-clicked. */
export function ActionButton({ onAction, ...rest }: Omit<Parameters<typeof Button>[0], "onClick"> & { onAction: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  return <Button {...rest} busy={busy} onClick={async () => { setBusy(true); try { await onAction(); } finally { setBusy(false); } }} />;
}

export function Spinner({ className }: { className?: string }) {
  return (
    <svg className={cx("animate-spin", className ?? "size-4")} viewBox="0 0 24 24" fill="none" aria-hidden>
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeOpacity=".25" strokeWidth="3" />
      <path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

// ---------------------------------------------------------------- layout
export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-1 max-w-3xl text-sm text-muted">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, description, actions, children, className, padded = true }: {
  title?: ReactNode; description?: ReactNode; actions?: ReactNode; children?: ReactNode; className?: string; padded?: boolean;
}) {
  return (
    <section className={cx("rounded-xl border border-border bg-surface shadow-sm", className)}>
      {(title || actions) && (
        <header className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-4">
          <div>
            {title && <h2 className="text-base font-semibold">{title}</h2>}
            {description && <p className="mt-0.5 text-sm text-muted">{description}</p>}
          </div>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={padded ? "p-5" : ""}>{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub, href }: { label: string; value: ReactNode; sub?: ReactNode; href?: string }) {
  const body = (
    <div className="rounded-xl border border-border bg-surface p-4 shadow-sm transition hover:border-accent/50">
      <div className="text-xs font-medium uppercase tracking-wide text-muted">{label}</div>
      <div className="mt-1.5 text-2xl font-semibold tabular-nums">{value}</div>
      {sub && <div className="mt-1 text-xs text-muted">{sub}</div>}
    </div>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

// ---------------------------------------------------------------- badges
export type Tone = "neutral" | "ok" | "warn" | "bad" | "info" | "accent" | "active";
const TONES: Record<Tone, string> = {
  neutral: "bg-surface-2 text-muted border-border",
  ok: "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-900",
  warn: "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-900",
  bad: "bg-red-50 text-red-700 border-red-200 dark:bg-red-950/40 dark:text-red-300 dark:border-red-900",
  info: "bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-950/40 dark:text-sky-300 dark:border-sky-900",
  accent: "bg-accent-soft text-accent border-accent/30",
  active: "bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-950/40 dark:text-blue-300 dark:border-blue-900",
};

export function Badge({ tone = "neutral", dot, pulse, children, className }: {
  tone?: Tone; dot?: boolean; pulse?: boolean; children: ReactNode; className?: string;
}) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium", TONES[tone], className)}>
      {dot && <span className={cx("size-1.5 rounded-full bg-current", pulse && "animate-pulse")} />}
      {children}
    </span>
  );
}

const STATUS_TONE: Record<TaskStatus, Tone> = {
  queued: "info", running: "active", analyzing: "active", planning: "active", implementing: "active",
  testing: "active", reviewing: "active", repairing: "active", pr_created: "accent", completed: "ok",
  failed: "bad", cancelled: "neutral", needs_human_attention: "warn",
};
export function StatusBadge({ status }: { status: TaskStatus }) {
  const tone = STATUS_TONE[status] ?? "neutral";
  return <Badge tone={tone} dot pulse={tone === "active"}>{humanize(status)}</Badge>;
}

const ROLE_TONE: Record<Role, Tone> = { owner: "accent", admin: "info", member: "neutral", viewer: "neutral" };
export const RoleBadge = ({ role }: { role: Role }) => <Badge tone={ROLE_TONE[role]}>{role}</Badge>;

// ---------------------------------------------------------------- tables
export function Table({ head, children, className }: { head: ReactNode[]; children: ReactNode; className?: string }) {
  return (
    <div className={cx("overflow-x-auto", className)}>
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-border text-xs uppercase tracking-wide text-muted">
            {head.map((h, i) => <th key={i} className="whitespace-nowrap px-4 py-2.5 font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">{children}</tbody>
      </table>
    </div>
  );
}
export const Td = ({ children, className, colSpan }: { children?: ReactNode; className?: string; colSpan?: number }) =>
  <td colSpan={colSpan} className={cx("px-4 py-3 align-middle", className)}>{children}</td>;

export function TableMessage({ cols, loading, error, empty, children }: {
  cols: number; loading?: boolean; error?: Error | null; empty?: boolean; children?: ReactNode;
}) {
  if (loading) return <tr><Td colSpan={cols} className="py-8 text-center text-muted"><Spinner className="mx-auto size-5" /></Td></tr>;
  if (error) return <tr><Td colSpan={cols} className="py-8 text-center text-red-600 dark:text-red-400">{error.message}</Td></tr>;
  if (empty) return <tr><Td colSpan={cols} className="py-8 text-center text-muted">{children ?? "Nothing here yet."}</Td></tr>;
  return null;
}

// ---------------------------------------------------------------- misc
export function Alert({ tone = "info", title, children }: { tone?: "info" | "warn" | "bad" | "ok"; title?: ReactNode; children?: ReactNode }) {
  return (
    <div role={tone === "bad" ? "alert" : "status"} className={cx("rounded-lg border px-4 py-3 text-sm", TONES[tone])}>
      {title && <div className="font-semibold">{title}</div>}
      {children && <div className={title ? "mt-0.5" : ""}>{children}</div>}
    </div>
  );
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border px-6 py-12 text-center">
      <div className="text-base font-semibold">{title}</div>
      {children && <div className="mt-1 max-w-md text-sm text-muted">{children}</div>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function LoadingBlock() {
  return <div className="flex justify-center py-16 text-muted"><Spinner className="size-6" /></div>;
}

export function ErrorBlock({ error, onRetry }: { error: Error; onRetry?: () => void }) {
  return (
    <Alert tone="bad" title="Could not load this page">
      {error.message}
      {onRetry && <div className="mt-2"><Button size="sm" onClick={onRetry}>Try again</Button></div>}
    </Alert>
  );
}

/** One-time secret (token / invite code) with a copy button. */
export function SecretBox({ label, value, onDismiss }: { label: ReactNode; value: string; onDismiss?: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="rounded-lg border border-amber-300 bg-amber-50 p-4 dark:border-amber-900 dark:bg-amber-950/30">
      <div className="text-sm text-amber-900 dark:text-amber-200">{label}</div>
      <div className="mt-2 flex items-center gap-2">
        <code className="min-w-0 flex-1 select-all break-all rounded-md border border-border bg-surface px-3 py-2 font-mono text-sm">{value}</code>
        <Button size="sm" onClick={async () => {
          try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 2000); } catch { /* user can select manually */ }
        }}>{copied ? "Copied ✓" : "Copy"}</Button>
        {onDismiss && <Button size="sm" variant="ghost" onClick={onDismiss}>Done</Button>}
      </div>
    </div>
  );
}

export function Field({ label, hint, htmlFor, children }: { label: ReactNode; hint?: ReactNode; htmlFor?: string; children: ReactNode }) {
  return (
    <div>
      <label className="label" htmlFor={htmlFor}>{label}</label>
      {children}
      {hint && <p className="hint">{hint}</p>}
    </div>
  );
}

export function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  return <a href={href} target="_blank" rel="noopener noreferrer" className="link">{children}</a>;
}
