"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, useEffect, useState } from "react";
import { get } from "@/lib/api";
import type { Health } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { Logo } from "./logo";
import { NotificationBell } from "./notification-bell";
import { useSession } from "./session";
import { Alert, Button, cx, EmptyState, RoleBadge, Spinner } from "./ui";

type NavItem = { href: string; label: string; icon: ReactNode; admin?: boolean; member?: boolean };

const I = (d: string) => (
  <svg viewBox="0 0 24 24" className="size-4 shrink-0" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

const NAV: { section?: string; items: NavItem[] }[] = [
  {
    items: [
      { href: "/dashboard", label: "Overview", icon: I("M3 12l9-8 9 8M5 10v10h14V10") },
      { href: "/tasks", label: "Tasks", icon: I("M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01") },
      { href: "/github", label: "GitHub", icon: I("M9 19c-5 1.5-5-2.5-7-3m14 6v-3.9a3.4 3.4 0 0 0-.9-2.6c3.1-.4 6.4-1.5 6.4-7A5.4 5.4 0 0 0 20 4.8 5 5 0 0 0 19.9 1S18.7.6 16 2.5a13.4 13.4 0 0 0-7 0C6.3.6 5.1 1 5.1 1A5 5 0 0 0 5 4.8a5.4 5.4 0 0 0-1.5 3.7c0 5.4 3.3 6.6 6.4 7A3.4 3.4 0 0 0 9 18.1V22") },
      { href: "/repositories", label: "Repositories", icon: I("M4 5a2 2 0 0 1 2-2h12v16H6a2 2 0 0 0-2 2zM4 19V5M8 7h6") },
      { href: "/usage", label: "Usage & cost", icon: I("M4 20V10M10 20V4M16 20v-7M22 20H2"), admin: true },
    ],
  },
  {
    section: "Settings",
    items: [
      { href: "/credentials", label: "Model keys", admin: true, icon: I("M15 7a4 4 0 1 1-3.9 4.9L3 20v-3l2-2v-2h2l2.1-2.1A4 4 0 0 1 15 7zM16 10h.01") },
      { href: "/routing", label: "Model routing", member: true, icon: I("M6 3v12M18 9v12M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM18 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM6 15c0-6 12-3 12-6") },
      { href: "/team", label: "Team", icon: I("M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM22 19v-1a4 4 0 0 0-3-3.9M16 4.1a3 3 0 0 1 0 5.8") },
      { href: "/account", label: "Account & tokens", icon: I("M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0") },
      { href: "/help", label: "Help", icon: I("M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01") },
    ],
  },
];

const PUBLIC_PATHS = ["/help"];

export function AppShell({ children }: { children: ReactNode }) {
  const { ready, me, org, orgId, setOrgId, signOut, isAdmin, canOperate } = useSession();
  const pathname = usePathname();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const isPublic = PUBLIC_PATHS.includes(pathname);

  useEffect(() => { if (ready && !me && !isPublic) router.replace("/login"); }, [ready, me, isPublic, router]);
  useEffect(() => setOpen(false), [pathname]);

  const health = useApi((signal) => get<Health>("/health", undefined, { auth: false, signal }), [], { enabled: !!me, pollMs: 60_000 });

  if (!ready || (!me && !isPublic)) {
    return <div className="flex min-h-screen items-center justify-center text-muted"><Spinner className="size-6" /></div>;
  }

  if (!me) {
    return (
      <div className="min-h-screen">
        <header className="flex items-center justify-between border-b border-border bg-surface px-6 py-3">
          <Link href="/login"><Logo /></Link>
          <Link href="/login"><Button size="sm" variant="primary">Sign in</Button></Link>
        </header>
        <main className="mx-auto max-w-5xl px-6 py-8">{children}</main>
      </div>
    );
  }

  const isActive = (href: string) => (href === "/dashboard" ? pathname === "/dashboard" : pathname === href || pathname.startsWith(href + "/"));

  const sidebar = (
    <nav className="flex h-full flex-col gap-6 overflow-y-auto px-3 py-5" aria-label="Main">
      <Link href="/dashboard" className="px-2"><Logo /></Link>
      {me.organizations.length > 0 && (
        <div className="px-2">
          <label htmlFor="org" className="mb-1 block text-xs font-medium uppercase tracking-wide text-muted">Organization</label>
          <select
            id="org" value={orgId ?? ""} onChange={(e) => setOrgId(e.target.value)}
            disabled={me.organizations.length < 2} className="input py-1.5"
          >
            {me.organizations.map((o) => <option key={o.organization_id} value={o.organization_id}>{o.name}</option>)}
          </select>
          {org && <div className="mt-2 flex items-center gap-2 text-xs text-muted">Your role <RoleBadge role={org.role} /></div>}
        </div>
      )}
      {NAV.map((group, gi) => (
        <div key={gi}>
          {group.section && <div className="mb-1 px-2 text-xs font-medium uppercase tracking-wide text-muted">{group.section}</div>}
          <ul className="space-y-0.5">
            {group.items.filter((i) => (!i.admin || isAdmin) && (!i.member || canOperate)).map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  aria-current={isActive(item.href) ? "page" : undefined}
                  className={cx(
                    "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm transition",
                    isActive(item.href) ? "bg-accent-soft font-medium text-accent" : "text-muted hover:bg-surface-2 hover:text-fg",
                  )}
                >
                  {item.icon}{item.label}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <div className="mt-auto border-t border-border px-2 pt-4">
        <div className="flex items-center gap-2.5">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-accent-soft text-sm font-semibold text-accent">
            {(me.display_name || me.email || "?").charAt(0).toUpperCase()}
          </span>
          <div className="min-w-0 flex-1">
            {me.display_name && <div className="truncate text-sm font-medium">{me.display_name}</div>}
            <div className="truncate text-xs text-muted" title={me.email}>{me.email}</div>
          </div>
        </div>
        <Button size="sm" variant="ghost" className="mt-3 w-full justify-start" onClick={() => { signOut(); router.replace("/login"); }}>
          Sign out
        </Button>
      </div>
    </nav>
  );

  const h = health.data;
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[16rem_1fr]">
      <aside className="sticky top-0 hidden h-screen border-r border-border bg-surface lg:block">{sidebar}</aside>

      {/* mobile */}
      <div className="sticky top-0 z-30 flex items-center justify-between border-b border-border bg-surface px-4 py-2.5 lg:hidden">
        <Link href="/dashboard"><Logo /></Link>
        <div className="flex items-center gap-2">
        <NotificationBell />
        <Button size="sm" variant="ghost" aria-expanded={open} aria-label="Menu" onClick={() => setOpen(!open)}>
          {I(open ? "M6 6l12 12M18 6L6 18" : "M4 7h16M4 12h16M4 17h16")}
        </Button>
        </div>
      </div>
      {open && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/40" onClick={() => setOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-72 border-r border-border bg-surface">{sidebar}</aside>
        </div>
      )}

      <main className="min-w-0 px-4 py-6 sm:px-8 sm:py-8">
        <div className="mx-auto max-w-6xl space-y-4">
          <div className="-mb-2 hidden justify-end lg:flex"><NotificationBell /></div>
          {h?.kill_switch && <Alert tone="bad" title="Global kill switch is on">The platform operator has paused all task processing. New issues are queued but nothing runs.</Alert>}
          {h && h.status !== "ok" && <Alert tone="warn" title="Backend degraded">The API cannot reach its database ({h.database}).</Alert>}
          {health.error && <Alert tone="bad" title="Backend unreachable">{health.error.message}</Alert>}
          <div>{children}</div>
        </div>
      </main>
    </div>
  );
}

/** Render children only when an organization is selected. */
export function RequireOrg({ children, admin, member }: { children: ReactNode; admin?: boolean; member?: boolean }) {
  const { orgId, isAdmin, canOperate } = useSession();
  if (!orgId) {
    return (
      <EmptyState
        title="You're not in an organization yet"
        action={<Link href="/account"><Button variant="primary">Accept an invite</Button></Link>}
      >
        Ask an organization admin for an invite code, then redeem it on your Account page.
      </EmptyState>
    );
  }
  if (admin && !isAdmin) {
    return <EmptyState title="Admins only">Only organization admins and owners can see this page. Ask an admin if you need access.</EmptyState>;
  }
  if (member && !canOperate) {
    return <EmptyState title="Members only">Viewers can&apos;t see this page. Ask an admin to make you a member if you need access.</EmptyState>;
  }
  return <>{children}</>;
}
