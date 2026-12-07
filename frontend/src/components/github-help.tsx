"use client";

import Link from "next/link";
import { useState } from "react";
import { Card, cx, ExternalLink } from "@/components/ui";

export const CLASSIC_TOKEN_URL = "https://github.com/settings/tokens/new?scopes=repo&description=DevPilot";
export const FINE_GRAINED_URL = "https://github.com/settings/personal-access-tokens/new";

/** Step-by-step token instructions; also shown on the GitHub page. */
export function TokenGuide({ compact }: { compact?: boolean }) {
  const [kind, setKind] = useState<"classic" | "fine">("classic");
  const steps = kind === "classic" ? [
    <>Open <ExternalLink href={CLASSIC_TOKEN_URL}>GitHub → New personal access token (classic)</ExternalLink>. Sign in to GitHub if asked.</>,
    <>Keep the note <code className="code">DevPilot</code> and choose an <b>Expiration</b> (e.g. 90 days; you&apos;ll reconnect with a new token when it expires).</>,
    <>Make sure the <code className="code">repo</code> scope is ticked (the link pre-selects it). Nothing else is needed.</>,
    <>Click <b>Generate token</b> and copy it (starts with <code className="code">ghp_</code>). GitHub shows it only once.</>,
    <>Organization using SAML SSO? Click <b>Configure SSO</b> next to the token and <b>Authorize</b> it for the organization.</>,
    <>On the <Link className="link" href="/github">GitHub</Link> page, enter the username or organization and paste the token, then <b>Connect</b>.</>,
  ] : [
    <>Open <ExternalLink href={FINE_GRAINED_URL}>GitHub → New fine-grained token</ExternalLink>. Name it <code className="code">DevPilot</code> and choose an expiration.</>,
    <>Set <b>Resource owner</b> to the account or organization whose repositories DevPilot should work on.</>,
    <>Under <b>Repository access</b>, choose <i>Only select repositories</i> and pick them (or <i>All repositories</i>).</>,
    <>Under <b>Repository permissions</b> set: <b>Contents</b>, <b>Pull requests</b> and <b>Issues</b> to <i>Read and write</i>. (<b>Metadata: Read</b> is added automatically.)</>,
    <>Click <b>Generate token</b> and copy it (starts with <code className="code">github_pat_</code>). For an organization, an org owner may need to approve the request first.</>,
    <>On the <Link className="link" href="/github">GitHub</Link> page, enter the username or organization and paste the token, then <b>Connect</b>.</>,
  ];
  return (
    <Card title={compact ? "How to create a token" : "Create a GitHub token"}
      description={<>DevPilot uses the token to read issues, push its own task branches, open pull requests and post reviews. <b>Fine-grained</b> tokens can be limited to specific repositories, so they&apos;re the safer choice; <b>classic</b> tokens are quicker to set up.</>}>
      <div role="tablist" className="mb-4 inline-flex rounded-lg border border-border p-0.5 text-sm">
        {([["classic", "Classic token (quickest)"], ["fine", "Fine-grained token (safest)"]] as const).map(([k, label]) => (
          <button key={k} type="button" role="tab" aria-selected={kind === k} onClick={() => setKind(k)}
            className={cx("rounded-md px-3 py-1.5 font-medium", kind === k ? "bg-accent text-accent-fg" : "text-muted hover:text-fg")}>
            {label}
          </button>
        ))}
      </div>
      <ol className="space-y-2.5 text-sm">
        {steps.map((s, n) => (
          <li key={n} className="flex gap-3">
            <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-surface-2 text-[11px] font-semibold">{n + 1}</span>
            <span className="text-muted [&_b]:text-fg">{s}</span>
          </li>
        ))}
      </ol>
      <div className="mt-4 rounded-lg border border-border bg-surface-2 p-3 text-xs text-muted">
        <b className="text-fg">Keep it safe:</b> treat the token like a password. Never put it in an issue, chat or code. DevPilot stores it encrypted for your
        organization only and never shows it again. To cut off access at any time, delete the token on GitHub or press <b>Disconnect</b>.
        {compact && <> More help: <Link className="link" href="/help#troubleshooting">troubleshooting</Link>.</>}
      </div>
    </Card>
  );
}

