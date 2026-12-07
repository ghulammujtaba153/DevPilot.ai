"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { useToast } from "@/components/feedback";
import { GitHubMark } from "@/components/github-mark";
import { useSession } from "@/components/session";
import { Alert, Badge, Button, Card, LoadingBlock, Spinner } from "@/components/ui";
import { post } from "@/lib/api";
import { GH_CHANNEL, GH_STATE_KEY } from "@/lib/github";
import type { GitHubInstallation } from "@/lib/types";

/** GitHub redirects here after installing the App or signing in (App setting: Callback URL). */
export default function GitHubCallbackPage() {
  return <Suspense fallback={<LoadingBlock />}><Callback /></Suspense>;
}

interface Choice { installation_id: number; account_login: string | null; account_type: string | null; connected_here: boolean }
interface LinkOut { organization_id: string; installation: GitHubInstallation | null; choices: Choice[]; selection: string | null }

type Result =
  | { kind: "working" }
  | { kind: "choose"; choices: Choice[]; selection: string }
  | { kind: "done"; inst: GitHubInstallation }
  | { kind: "pending" }
  | { kind: "error"; message: string };

function Callback() {
  const params = useSearchParams();
  const router = useRouter();
  const toast = useToast();
  const { refreshMe, setOrgId } = useSession();
  const [result, setResult] = useState<Result>({ kind: "working" });
  const [picking, setPicking] = useState<number | null>(null);
  const ran = useRef(false);

  async function finish(r: LinkOut) {
    if (!r.installation) {
      if (r.choices.length && r.selection) setResult({ kind: "choose", choices: r.choices, selection: r.selection });
      else setResult({ kind: "error", message: "GitHub returned no installation to connect." });
      return;
    }
    window.sessionStorage.removeItem(GH_STATE_KEY);
    await refreshMe(r.organization_id);
    setOrgId(r.organization_id);
    setResult({ kind: "done", inst: r.installation });
    toast(`Connected ${r.installation.account_login}`);
    // Tell the /github tab this connection was started from, so it refreshes.
    if (typeof BroadcastChannel !== "undefined") {
      const ch = new BroadcastChannel(GH_CHANNEL);
      ch.postMessage({ type: "linked", account: r.installation.account_login, organization_id: r.organization_id });
      ch.close();
    }
  }

  useEffect(() => {
    if (ran.current) return; // the code is single-use: never submit twice (React strict mode)
    ran.current = true;
    const code = params.get("code");
    const installationId = Number(params.get("installation_id")) || null; // absent when only signing in
    const setupAction = params.get("setup_action");
    const state = params.get("state") || window.sessionStorage.getItem(GH_STATE_KEY);
    window.history.replaceState(null, "", "/github/callback"); // drop code/state from the address bar

    if (setupAction === "request") { setResult({ kind: "pending" }); return; }
    if (params.get("error")) {
      setResult({ kind: "error", message: params.get("error_description") || "GitHub sign-in was cancelled." });
      return;
    }
    if (!code) {
      setResult({ kind: "error", message: installationId
        ? "The App was installed, but GitHub did not send a sign-in code. In the GitHub App settings tick “Request user authorization (OAuth) during installation”, then use “Link existing installation” on the GitHub page."
        : "GitHub did not send a sign-in code. Start again from the GitHub page." });
      return;
    }
    if (!state) { setResult({ kind: "error", message: "This connection wasn't started from DevPilot. Start again from the GitHub page." }); return; }

    (async () => {
      try {
        await finish(await post<LinkOut>("/github/link", { installation_id: installationId, code, state }));
      } catch (e) {
        setResult({ kind: "error", message: (e as Error).message });
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params]);

  async function pick(c: Choice, selection: string) {
    setPicking(c.installation_id);
    try {
      await finish(await post<LinkOut>("/github/link/select", { installation_id: c.installation_id, selection }));
    } catch (e) {
      setResult({ kind: "error", message: (e as Error).message });
    } finally {
      setPicking(null);
    }
  }

  return (
    <div className="mx-auto max-w-lg pt-10">
      <Card title="Connect GitHub">
        {result.kind === "working" && (
          <div className="flex items-center gap-3 text-sm text-muted"><Spinner /> Verifying with GitHub and syncing repositories…</div>
        )}
        {result.kind === "choose" && (
          <div className="space-y-3">
            <p className="text-sm text-muted">The DevPilot App is installed on several GitHub accounts you can access. Which one do you want to connect?</p>
            <ul className="space-y-2">
              {result.choices.map((c) => (
                <li key={c.installation_id} className="flex items-center gap-3 rounded-lg border border-border p-3">
                  <GitHubMark />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-semibold">{c.account_login}</div>
                    <div className="text-xs text-muted">{c.account_type === "Organization" ? "organization" : "personal account"}</div>
                  </div>
                  {c.connected_here ? <Badge tone="ok" dot>already connected</Badge> : (
                    <Button size="sm" variant="primary" busy={picking === c.installation_id} disabled={picking !== null}
                      onClick={() => pick(c, result.selection)}>Connect</Button>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {result.kind === "done" && (
          <div className="space-y-4">
            <Alert tone="ok" title={`${result.inst.account_login} is connected`}>
              {result.inst.repositories} {result.inst.repositories === 1 ? "repository is" : "repositories are"} now available to DevPilot.
              Add the trigger label to an issue in one of them to start a task.
            </Alert>
            <p className="text-sm text-muted">Your DevPilot GitHub page in the other tab has been updated. You can close this tab.</p>
            <div className="flex gap-2">
              <Button variant="primary" onClick={() => { window.close(); router.replace("/github"); }}>Close this tab</Button>
              <Button onClick={() => router.replace("/github")}>Open GitHub page here</Button>
            </div>
          </div>
        )}
        {result.kind === "pending" && (
          <Alert tone="info" title="Waiting for approval">
            You asked a GitHub organization owner to install the App. Once they approve it, come back and click
            “Link existing installation”. <Link href="/github" className="underline">Back to the GitHub page</Link>
          </Alert>
        )}
        {result.kind === "error" && (
          <div className="space-y-4">
            <Alert tone="bad" title="Could not connect">{result.message}</Alert>
            <Link href="/github"><Button>Back to the GitHub page</Button></Link>
          </div>
        )}
      </Card>
    </div>
  );
}
