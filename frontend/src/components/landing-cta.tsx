"use client";

import Link from "next/link";
import { useSession } from "@/components/session";
import { cx } from "@/components/ui";

const base = "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition";
const sizes = { md: "h-9 px-3.5 text-sm", lg: "h-11 px-5 text-sm" };

/** Sign-in / sign-up buttons that turn into "Open dashboard" once signed in. */
export function LandingActions({ size = "lg", secondary = true }: { size?: "md" | "lg"; secondary?: boolean }) {
  const { ready, me } = useSession();
  if (ready && me) {
    return (
      <Link href="/dashboard" className={cx(base, sizes[size], "bg-accent text-accent-fg shadow-sm hover:opacity-90")}>
        Open dashboard →
      </Link>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-3">
      <Link href="/login?mode=signup" className={cx(base, sizes[size], "bg-accent text-accent-fg shadow-sm hover:opacity-90")}>
        Create free account
      </Link>
      {secondary && (
        <Link href="/login" className={cx(base, sizes[size], "border border-border bg-surface hover:bg-surface-2")}>
          Log in
        </Link>
      )}
    </div>
  );
}
