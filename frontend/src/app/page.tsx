import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import { GitHubMark } from "@/components/github-mark";
import { LandingActions } from "@/components/landing-cta";
import { Logo } from "@/components/logo";

export const metadata: Metadata = {
  title: { absolute: "DevPilot AI: from GitHub issue to reviewed pull request" },
  description: "Label a GitHub issue. DevPilot plans, writes, tests and reviews the change, then opens a pull request for your team.",
};

// ---------------------------------------------------------------- content
const PIPELINE = [
  ["Issue labeled", "Someone adds the devpilot label to a GitHub issue."],
  ["Analyze", "Reads the issue and maps the relevant parts of the repository."],
  ["Plan", "Writes a step-by-step plan for the change."],
  ["Implement", "Edits the code in an isolated workspace."],
  ["Test", "Runs your tests and linters, and repairs failures."],
  ["Review", "A second model reviews the diff independently."],
  ["Pull request", "Opens a PR with a full report. A human merges."],
] as const;

const FEATURES: { title: string; text: string; icon: string }[] = [
  {
    title: "Issue → pull request, automatically",
    text: "One label starts the whole pipeline. You get a branch, a clean diff, passing tests and a written report, all in a pull request.",
    icon: "M6 3v12M18 9v12M6 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM18 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM6 15c0-6 12-3 12-6",
  },
  {
    title: "Tested before you see it",
    text: "Your own test, lint and type-check commands run in a sandbox. Failures are diagnosed and repaired within a budget you control.",
    icon: "M9 12l2 2 4-4M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20z",
  },
  {
    title: "Independent AI review",
    text: "A separate reviewer model checks every change for correctness and risk before the pull request is opened.",
    icon: "M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  },
  {
    title: "Connect personal or org GitHub",
    text: "Paste a GitHub token for your own account or a GitHub organization in the dashboard. It's stored encrypted for your organization only.",
    icon: "M9 19c-5 1.5-5-2.5-7-3m14 6v-3.9a3.4 3.4 0 0 0-.9-2.6c3.1-.4 6.4-1.5 6.4-7A5.4 5.4 0 0 0 20 4.8 5 5 0 0 0 19.9 1S18.7.6 16 2.5a13.4 13.4 0 0 0-7 0C6.3.6 5.1 1 5.1 1A5 5 0 0 0 5 4.8a5.4 5.4 0 0 0-1.5 3.7c0 5.4 3.3 6.6 6.4 7A3.4 3.4 0 0 0 9 18.1V22",
  },
  {
    title: "Bring your own model keys",
    text: "Use Anthropic, OpenAI, Gemini, Qwen, DeepSeek, Mistral or xAI. Keys are encrypted per organization and never shown again.",
    icon: "M15 7a4 4 0 1 1-3.9 4.9L3 20v-3l2-2v-2h2l2.1-2.1A4 4 0 0 1 15 7zM16 10h.01",
  },
  {
    title: "Per-step model routing",
    text: "Pick a model for each job: a fast one for triage, a strong one for planning and code, a different one for review.",
    icon: "M4 6h16M4 12h10M4 18h6",
  },
  {
    title: "Live task tracking",
    text: "Follow each task through every stage with a timeline, test results, review verdict, changed files, and retry or cancel controls.",
    icon: "M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01",
  },
  {
    title: "Usage & cost",
    text: "See tokens and estimated spend by model and by repository, so there are no surprises at the end of the month.",
    icon: "M4 20V10M10 20V4M16 20v-7M22 20H2",
  },
  {
    title: "Teams & roles",
    text: "Invite teammates as owner, admin, member or viewer. Admins manage keys and connections; everyone can follow the work.",
    icon: "M16 19v-1a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v1M9 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM22 19v-1a4 4 0 0 0-3-3.9M16 4.1a3 3 0 0 1 0 5.8",
  },
];

const SAFETY = [
  ["Never merges", "DevPilot only opens pull requests. Merging is always a human decision."],
  ["Your keys, your access", "Each organization brings its own GitHub token and model keys, encrypted and never shown again."],
  ["Verified connections", "DevPilot checks with GitHub what the token can write to before connecting anything."],
  ["Own branches only", "DevPilot pushes only to its own task branches, never to your default branch."],
  ["Encrypted secrets", "Model keys are encrypted at rest and bound to your organization."],
  ["Audit trail & kill switch", "Security decisions are logged, and all work can be stopped instantly."],
] as const;

// ---------------------------------------------------------------- pieces
function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={d} />
    </svg>
  );
}

function Section({ id, eyebrow, title, intro, children }: { id?: string; eyebrow: string; title: string; intro?: string; children: ReactNode }) {
  return (
    <section id={id} className="mx-auto max-w-6xl scroll-mt-20 px-6 py-20">
      <div className="max-w-2xl">
        <div className="text-xs font-semibold uppercase tracking-wider text-accent">{eyebrow}</div>
        <h2 className="mt-2 text-3xl font-semibold tracking-tight">{title}</h2>
        {intro && <p className="mt-3 text-muted">{intro}</p>}
      </div>
      <div className="mt-10">{children}</div>
    </section>
  );
}

/** A static picture of the task view, so visitors see what they'll get. */
function ProductPreview() {
  const stages = ["queued", "analyzing", "planning", "implementing", "testing", "reviewing", "pr created"];
  return (
    <div className="rounded-2xl border border-border bg-surface p-2 shadow-xl shadow-accent/5">
      <div className="flex items-center gap-1.5 border-b border-border px-3 pb-2 pt-1">
        <span className="size-2.5 rounded-full bg-red-400/70" /><span className="size-2.5 rounded-full bg-amber-400/70" /><span className="size-2.5 rounded-full bg-emerald-400/70" />
        <span className="ml-3 truncate font-mono text-[11px] text-muted">devpilot / tasks / issue #1</span>
      </div>
      <div className="space-y-4 p-4">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="text-xs text-muted">acme/shop · issue #1</div>
            <div className="font-semibold">Apply price ranges in the cart</div>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-2 py-0.5 text-xs font-medium text-emerald-600 dark:text-emerald-400">
            <span className="size-1.5 rounded-full bg-current" />completed
          </span>
        </div>
        <ol className="space-y-2">
          {stages.map((s, n) => (
            <li key={s} className="flex items-center gap-3 text-sm">
              <span className="flex size-5 items-center justify-center rounded-full bg-accent text-[10px] font-bold text-accent-fg">✓</span>
              <span className="capitalize">{s}</span>
              <span className="ml-auto font-mono text-[11px] text-muted">{["0:00", "0:04", "0:21", "0:58", "1:40", "2:12", "2:31"][n]}</span>
            </li>
          ))}
        </ol>
        <div className="grid grid-cols-3 gap-2 text-center">
          {[["Tests", "12 passed"], ["Review", "approved"], ["Diff", "+12 −1"]].map(([k, v]) => (
            <div key={k} className="rounded-lg bg-surface-2 px-2 py-2">
              <div className="text-[11px] text-muted">{k}</div>
              <div className="text-sm font-semibold">{v}</div>
            </div>
          ))}
        </div>
        <div className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm">
          <GitHubMark /> <span className="font-medium">Pull request #2 opened</span>
          <span className="ml-auto text-xs text-muted">waiting for your review</span>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- page
export default function LandingPage() {
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-20 border-b border-border/70 bg-bg/80 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center justify-between px-6">
          <Link href="/"><Logo /></Link>
          <nav className="hidden items-center gap-7 text-sm text-muted md:flex">
            <a href="#how" className="hover:text-fg">How it works</a>
            <a href="#features" className="hover:text-fg">Features</a>
            <a href="#security" className="hover:text-fg">Security</a>
          </nav>
          <LandingActions size="md" />
        </div>
      </header>

      <main>
        {/* hero */}
        <section className="relative overflow-hidden">
          <div aria-hidden className="pointer-events-none absolute inset-x-0 -top-40 mx-auto h-[480px] max-w-4xl rounded-full bg-accent/15 blur-3xl" />
          <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-6 pb-20 pt-16 lg:grid-cols-[1.1fr_1fr] lg:pt-24">
            <div>
              <span className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1 text-xs font-medium text-muted">
                <span className="size-1.5 rounded-full bg-emerald-500" /> AI engineer for your GitHub issues
              </span>
              <h1 className="mt-5 text-4xl font-semibold leading-tight tracking-tight sm:text-5xl">
                From GitHub issue to <span className="text-accent">reviewed pull request</span>, on autopilot.
              </h1>
              <p className="mt-5 max-w-xl text-lg text-muted">
                Add one label to an issue. DevPilot plans the change, writes the code, runs your tests, has it independently
                reviewed, and opens a pull request for your team to merge.
              </p>
              <div className="mt-8"><LandingActions /></div>
              <p className="mt-4 text-xs text-muted">Bring your own model keys · works with personal and organization GitHub accounts · never merges on its own</p>
            </div>
            <ProductPreview />
          </div>
        </section>

        {/* how it works */}
        <div className="border-y border-border bg-surface">
          <Section id="how" eyebrow="How it works" title="Seven steps, zero babysitting"
            intro="Every task moves through the same transparent pipeline. You can watch each stage live in the dashboard.">
            <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-7">
              {PIPELINE.map(([title, text], n) => (
                <li key={title} className="relative rounded-xl border border-border bg-bg p-4">
                  <div className="flex size-7 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-fg">{n + 1}</div>
                  <div className="mt-3 text-sm font-semibold">{title}</div>
                  <p className="mt-1 text-xs leading-relaxed text-muted">{text}</p>
                </li>
              ))}
            </ol>
          </Section>
        </div>

        {/* features */}
        <Section id="features" eyebrow="Features" title="Everything your team needs to delegate the busywork"
          intro="One dashboard for connecting GitHub, choosing models, following tasks and keeping costs in check.">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((f) => (
              <div key={f.title} className="rounded-xl border border-border bg-surface p-5 transition hover:border-accent/50 hover:shadow-sm">
                <div className="flex size-9 items-center justify-center rounded-lg bg-accent-soft text-accent"><Icon d={f.icon} /></div>
                <h3 className="mt-4 font-semibold">{f.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-muted">{f.text}</p>
              </div>
            ))}
          </div>
        </Section>

        {/* github connect */}
        <div className="border-y border-border bg-surface">
          <section className="mx-auto grid max-w-6xl items-center gap-10 px-6 py-20 lg:grid-cols-2">
            <div>
              <div className="text-xs font-semibold uppercase tracking-wider text-accent">GitHub</div>
              <h2 className="mt-2 text-3xl font-semibold tracking-tight">Connect in a minute: your account or your organization</h2>
              <p className="mt-3 text-muted">
                Open the GitHub page in the dashboard, enter your GitHub username or organization and a token, and click
                <b className="text-fg"> Connect</b>. Every repository the token can write to shows up, ready for labeled issues.
              </p>
              <ul className="mt-6 space-y-2 text-sm">
                {["Personal accounts and GitHub organizations", "Your own token, encrypted per organization", "Only repositories the token can write to", "Disconnect any time; the token is deleted"].map((t) => (
                  <li key={t} className="flex items-center gap-2"><span className="text-emerald-500">✓</span>{t}</li>
                ))}
              </ul>
            </div>
            <div className="space-y-3">
              {[["your-username", "personal account", "3 repositories", true], ["your-company", "organization", "12 repositories", false]].map(([name, kind, repos, person]) => (
                <div key={name as string} className="flex items-center gap-3 rounded-xl border border-border bg-bg p-4">
                  <div className={`flex size-10 items-center justify-center bg-surface-2 text-muted ${person ? "rounded-full" : "rounded-lg"}`}><GitHubMark className="size-5" /></div>
                  <div>
                    <div className="flex items-center gap-2 text-sm font-semibold">{name}
                      <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[11px] font-medium text-muted">{kind}</span>
                    </div>
                    <div className="text-xs text-muted">{repos} shared with DevPilot</div>
                  </div>
                  <span className="ml-auto inline-flex items-center gap-1.5 text-xs font-medium text-emerald-600 dark:text-emerald-400"><span className="size-1.5 rounded-full bg-current" />connected</span>
                </div>
              ))}
              <div className="flex items-center justify-center gap-2 rounded-xl border border-dashed border-border p-4 text-sm text-muted">
                <GitHubMark /> Connect another account or organization
              </div>
            </div>
          </section>
        </div>

        {/* security */}
        <Section id="security" eyebrow="Security" title="Built so you stay in control"
          intro="DevPilot is designed around least privilege and human approval.">
          <div className="grid gap-x-8 gap-y-6 sm:grid-cols-2 lg:grid-cols-3">
            {SAFETY.map(([title, text]) => (
              <div key={title} className="flex gap-3">
                <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-emerald-500/10 text-xs text-emerald-600 dark:text-emerald-400">✓</span>
                <div>
                  <div className="font-semibold">{title}</div>
                  <p className="mt-1 text-sm text-muted">{text}</p>
                </div>
              </div>
            ))}
          </div>
        </Section>

        {/* final CTA */}
        <section className="mx-auto max-w-6xl px-6 pb-24">
          <div className="rounded-2xl bg-accent px-8 py-14 text-center text-accent-fg">
            <h2 className="text-3xl font-semibold tracking-tight">Let your backlog open its own pull requests</h2>
            <p className="mx-auto mt-3 max-w-xl opacity-85">Create an account, connect GitHub, add a model key, and label your first issue.</p>
            <div className="mt-8 flex justify-center gap-3">
              <Link href="/login?mode=signup" className="inline-flex h-11 items-center rounded-lg bg-white px-5 text-sm font-semibold text-indigo-700 hover:bg-white/90">Get started</Link>
              <Link href="/login" className="inline-flex h-11 items-center rounded-lg border border-white/40 px-5 text-sm font-semibold hover:bg-white/10">Log in</Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-border">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-8 text-sm text-muted">
          <Logo />
          <div className="flex gap-6">
            <a href="#features" className="hover:text-fg">Features</a>
            <a href="#security" className="hover:text-fg">Security</a>
            <Link href="/login" className="hover:text-fg">Log in</Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
