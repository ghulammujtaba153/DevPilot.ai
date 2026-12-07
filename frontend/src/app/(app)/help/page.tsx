"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { TokenGuide } from "@/components/github-help";
import { useSession } from "@/components/session";
import { Card, ExternalLink, PageHeader, RoleBadge, Table, Td } from "@/components/ui";
import type { Role } from "@/lib/types";

const ROLES: [Role, string][] = [
  ["owner", "Everything an admin can do, plus grant or remove owners. An organization always keeps at least one owner."],
  ["admin", "Connect GitHub accounts, change repository settings, manage model keys and routing, invite and remove members, change roles (except owner), see usage and cost."],
  ["member", "Run DevPilot on issues and review pull requests from the dashboard; see tasks, the team and routing; cancel or retry tasks."],
  ["viewer", "Read-only access to tasks, repositories, repository settings and the team."],
];

const SECTIONS: [string, string][] = [
  ["start", "Getting started"],
  ["github-token", "Create a GitHub token"],
  ["using", "Using DevPilot"],
  ["repo-settings", "Repository settings"],
  ["notifications", "Notifications"],
  ["providers", "AI providers & routing"],
  ["roles", "Roles"],
  ["troubleshooting", "Troubleshooting"],
  ["faq", "FAQ"],
];

const TROUBLE: [string, ReactNode][] = [
  ["“GitHub rejected this token (wrong, expired or revoked)”",
    <>The token was mistyped, has expired, or was deleted on GitHub. <a className="link" href="#github-token">Create a new token</a> and connect again with it; this replaces the old one.</>],
  ["“this token can't write to any repository of …”",
    <>The token is valid but can&apos;t push anywhere in that account. Classic tokens need the <code className="code">repo</code> scope. Fine-grained tokens must have the right <b>resource owner</b>, include the repositories, and have <b>Contents: Read and write</b>. For an organization, an org owner may also need to approve fine-grained tokens (Organization settings → Personal access tokens), or authorize classic tokens for SSO (<i>Configure SSO</i> next to the token).</>],
  ["“GitHub account … was not found”",
    <>Check the spelling of the username or organization: it&apos;s the part after <code className="code">github.com/</code>, e.g. <code className="code">octocat</code>, not a URL or e-mail.</>],
  ["A repository I expected isn't listed",
    <>DevPilot only lists repositories the token can <b>push</b> to that aren&apos;t archived. Give the token access to it (fine-grained: edit the token&apos;s repository list), then press <b>Sync repositories</b> on the GitHub page. A repository already connected by another DevPilot organization can&apos;t be added until they disconnect it.</>],
  ["I added the label but nothing happened",
    <>DevPilot checks GitHub about once a minute and only while the worker is running. Make sure the label matches the repository&apos;s <b>trigger label</b> exactly (see its Settings), the repository is enabled, and the issue is open. To run it again later, remove the label and add it again, or use <b>Run DevPilot</b> on the repository page.</>],
  ["“GitHub refused to create the issue / post the review”",
    <>The token lacks a permission. Fine-grained tokens need <b>Issues: Read and write</b> to create issues and <b>Pull requests: Read and write</b> to post reviews and open pull requests. Classic tokens with <code className="code">repo</code> already have both.</>],
  ["“GitHub rejected this repository's credentials; reconnect it”",
    <>The stored token stopped working (expired or revoked), and the connection is marked <i>suspended</i>. Create a new token and connect the same account again on the GitHub page.</>],
  ["A task stopped with “credentials: no API key configured…”",
    <>The model routing uses a provider your organization has no key for. Add the key under <Link className="link" href="/credentials">Model keys</Link> (or change <Link className="link" href="/routing">routing</Link>), then retry the task.</>],
  ["“rejected this API key” / “could not reach provider”",
    <>The AI provider said the key is invalid, expired, or has no billing, or it couldn&apos;t be reached. Create a new key on the provider&apos;s site, or try again later.</>],
  ["A check command was rejected in repository settings",
    <>Commands run in a sandbox and must start with an allowed tool (python, pytest, ruff, mypy, npm, npx, pnpm, yarn, node, go, cargo, make…). Shell tricks such as <code className="code">&amp;&amp;</code>, pipes, <code className="code">rm</code> or <code className="code">curl</code> aren&apos;t allowed. Leave it empty to let DevPilot detect the command.</>],
];

const FAQ: [string, ReactNode][] = [
  ["Can every user connect their own GitHub?",
    "Yes. Signing up creates your own DevPilot organization where you are the owner, and you connect your GitHub account or organization with your own token. Teammates you invite use your organization's connection."],
  ["Who can see my GitHub token or API keys?",
    "Nobody, not even admins. They are encrypted for your organization only and never shown again; only a short hint (like ghp_…a1b2) is displayed. To change one, save a new one."],
  ["Which GitHub user opens the pull requests?",
    "The owner of the token. Pull requests, comments and reviews appear as that GitHub user. Many teams create a separate “bot” GitHub user for this."],
  ["Does DevPilot merge pull requests or approve them?",
    "Never. It opens pull requests for a human to merge, and its pull request reviews are comment-only: no approve, no request changes."],
  ["Can DevPilot change any file?",
    "No. It never touches the platform's protected paths (like .git/ and CI workflows) or the extra protected paths you set per repository, and it only pushes to its own task branches."],
  ["How do I stop DevPilot?",
    "Cancel a single task on its page, disable a repository in its settings, disconnect the GitHub account, or revoke the token on GitHub; access ends immediately."],
  ["Why use a different model for review?",
    "The reviewer shouldn't share the coder's blind spots. The routing page warns you if they are the same."],
  ["I lost my DevPilot API token",
    "Create a new one under Account while signed in, and revoke the ones you no longer use."],
];

export default function HelpPage() {
  const { catalog } = useSession();
  return (
    <>
      <PageHeader title="Help" description="Step-by-step guides, troubleshooting and answers to common questions." />
      <div className="lg:grid lg:grid-cols-[12rem_1fr] lg:gap-8">
        <nav aria-label="On this page" className="mb-6 lg:sticky lg:top-8 lg:mb-0 lg:self-start">
          <div className="label">On this page</div>
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm lg:block lg:space-y-1.5">
            {SECTIONS.map(([id, label]) => <li key={id}><a href={`#${id}`} className="text-muted hover:text-fg">{label}</a></li>)}
          </ul>
        </nav>

        <div className="min-w-0 space-y-6">
          <Section id="start">
            <Card title="Getting started" description="About 5 minutes, for a new organization owner or admin.">
              <ol className="space-y-4">
                <Step n={1} title="Create your account">
                  <Link className="link" href="/login?mode=signup">Sign up</Link> with your e-mail. This also creates your own DevPilot organization, where you are the owner.
                </Step>
                <Step n={2} title="Connect GitHub">
                  <a className="link" href="#github-token">Create a GitHub token</a>, then open the <Link className="link" href="/github">GitHub</Link> page, enter your GitHub username or organization and paste the token. Your repositories appear under <Link className="link" href="/repositories">Repositories</Link>.
                </Step>
                <Step n={3} title="Add an AI model key">
                  Under <Link className="link" href="/credentials">Model keys</Link>, pick a provider (e.g. Gemini), paste your API key and save. It&apos;s checked with the provider first. Using other models? Adjust <Link className="link" href="/routing">Model routing</Link>.
                </Step>
                <Step n={4} title="Run your first task">
                  Open a repository and press <b>Run DevPilot</b> on an issue, or add the <code className="code">devpilot</code> label to an issue on GitHub. Follow along under <Link className="link" href="/tasks">Tasks</Link>; DevPilot opens a pull request when it&apos;s done.
                </Step>
                <Step n={5} title="Invite your team (optional)">
                  On <Link className="link" href="/team">Team</Link>, create an invite and send the one-time code privately. Teammates use your organization&apos;s GitHub connection and keys.
                </Step>
              </ol>
            </Card>
          </Section>

          <Section id="github-token"><TokenGuide /></Section>

          <Section id="using">
            <Card title="Using DevPilot">
              <div className="grid gap-4 md:grid-cols-2">
                <Feature icon="▶" title="Fix an issue from the dashboard">
                  Repositories → a repository → <b>Run DevPilot</b>. Pick an open issue, or describe a new one and DevPilot creates it on GitHub. It plans, edits code, runs your tests, repairs failures, reviews its own change and opens a pull request.
                </Feature>
                <Feature icon="🏷" title="…or with a label on GitHub">
                  Add the repository&apos;s trigger label (default <code className="code">devpilot</code>) to an issue. DevPilot picks it up within about a minute. Remove and re-add the label to run it again.
                </Feature>
                <Feature icon="📝" title="Review a pull request">
                  Repository → <b>Review a pull request</b> → <b>Review</b>, or add the <code className="code">devpilot-review</code> label to a PR. DevPilot posts a comment-only review with inline comments on changed lines. It never approves or merges.
                </Feature>
                <Feature icon="🔍" title="Follow and control tasks">
                  <Link className="link" href="/tasks">Tasks</Link> shows every run with its live timeline, test results, review and cost. Members can cancel a running task or retry a failed one.
                </Feature>
              </div>
              <div className="mt-4 rounded-lg bg-surface-2 p-4 text-sm">
                <div className="font-medium">Write issues DevPilot can act on</div>
                <ul className="mt-2 list-disc space-y-1 pl-5 text-muted">
                  <li>Say what&apos;s wrong and what you expect instead, e.g. “<i>cart total shows 10.999; it should round to 2 decimals</i>”.</li>
                  <li>Name the files, functions or endpoints involved if you know them.</li>
                  <li>Include an error message or steps to reproduce for bugs.</li>
                  <li>Keep it to one change. Large or vague requests are marked <i>needs attention</i> instead of guessed at.</li>
                </ul>
              </div>
            </Card>
          </Section>

          <Section id="repo-settings">
            <Card title="Repository settings" description="Repository → Settings. Admins and owners can change them; everyone can view them.">
              <dl className="grid gap-4 text-sm sm:grid-cols-2">
                <Def term="Enabled">When off, labels are ignored, nothing can be started, and running tasks stop at their next step.</Def>
                <Def term="Trigger label / review label">The GitHub labels that start an issue fix or a PR review. Must be different from each other. Leave the trigger label empty for the default.</Def>
                <Def term="Check commands">Test, lint and type-check commands, e.g. <code className="code">python -m pytest -q</code> or <code className="code">npm test</code>. Leave empty to auto-detect.</Def>
                <Def term="Extra protected paths">Files or folders DevPilot must never change in this repository, e.g. <code className="code">migrations/</code>. Added on top of the platform&apos;s list.</Def>
              </dl>
            </Card>
          </Section>

          <Section id="notifications">
            <Card title="Notifications">
              <p className="text-sm text-muted">
                The bell at the top right shows when a pull request is opened, a review is posted, a task fails, or a task needs a human.
                It updates about every 20 seconds and pops up new ones. Click one to open its task; use <b>Mark all read</b> to clear the badge.
                Choose which kinds you get on your <Link className="link" href="/account#notifications">Account</Link> page.
              </p>
            </Card>
          </Section>

          <Section id="providers">
            <div className="space-y-6">
              <Card title="Supported AI providers" description="Usage is billed by the provider to your own account." padded={false}>
                <Table head={["Provider", "Name in routing", "Key", "Example models"]}>
                  {(catalog?.providers ?? []).map((p) => (
                    <tr key={p.name}>
                      <Td className="font-medium">{p.label}</Td>
                      <Td><code className="code">{p.name}</code></Td>
                      <Td><ExternalLink href={p.key_url}>Get a key</ExternalLink>{p.key_format && <div className="text-xs text-muted">{p.key_format}</div>}</Td>
                      <Td><div className="flex flex-wrap gap-1">{p.example_models.map((m) => <code key={m} className="code">{p.name}:{m}</code>)}</div></Td>
                    </tr>
                  ))}
                </Table>
              </Card>
              {catalog && (
                <Card title="What each step does" padded={false}>
                  <Table head={["Step", "Description", "Platform default"]}>
                    {Object.entries(catalog.capabilities).map(([cap, text]) => (
                      <tr key={cap}>
                        <Td><code className="code">{cap}</code></Td>
                        <Td className="text-muted">{text}</Td>
                        <Td>{catalog.default_routing[cap] ? <code className="code">{catalog.default_routing[cap]}</code> : "—"}</Td>
                      </tr>
                    ))}
                  </Table>
                </Card>
              )}
            </div>
          </Section>

          <Section id="roles">
            <Card title="Roles" padded={false}>
              <Table head={["Role", "Can"]}>
                {ROLES.map(([r, text]) => <tr key={r}><Td><RoleBadge role={r} /></Td><Td className="text-muted">{text}</Td></tr>)}
              </Table>
            </Card>
          </Section>

          <Section id="troubleshooting"><Card title="Troubleshooting"><Accordion items={TROUBLE} /></Card></Section>
          <Section id="faq"><Card title="FAQ"><Accordion items={FAQ} /></Card></Section>
        </div>
      </div>
    </>
  );
}

function Section({ id, children }: { id: string; children: ReactNode }) {
  return <section id={id} className="scroll-mt-6">{children}</section>;
}

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <li className="flex gap-3">
      <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-fg">{n}</span>
      <div className="text-sm"><div className="font-medium">{title}</div><p className="mt-0.5 text-muted">{children}</p></div>
    </li>
  );
}

function Feature({ icon, title, children }: { icon: string; title: string; children: ReactNode }) {
  return (
    <div className="rounded-lg border border-border p-4">
      <div className="flex items-center gap-2 text-sm font-semibold"><span aria-hidden>{icon}</span>{title}</div>
      <p className="mt-1.5 text-sm text-muted">{children}</p>
    </div>
  );
}

function Def({ term, children }: { term: string; children: ReactNode }) {
  return <div><dt className="font-medium">{term}</dt><dd className="mt-0.5 text-muted">{children}</dd></div>;
}

function Accordion({ items }: { items: [string, ReactNode][] }) {
  return (
    <div className="divide-y divide-border">
      {items.map(([q, a]) => (
        <details key={q} className="group py-3">
          <summary className="cursor-pointer list-none text-sm font-medium marker:hidden">
            <span className="mr-2 inline-block text-muted transition group-open:rotate-90">›</span>{q}
          </summary>
          <div className="mt-2 pl-5 text-sm text-muted">{a}</div>
        </details>
      ))}
    </div>
  );
}
