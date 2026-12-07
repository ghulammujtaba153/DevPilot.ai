"use client";

import { type FormEvent, useState } from "react";
import { RequireOrg } from "@/components/app-shell";
import { useConfirm, useToast } from "@/components/feedback";
import { useSession } from "@/components/session";
import { Alert, Button, Card, ErrorBlock, LoadingBlock, PageHeader, Table, Td } from "@/components/ui";
import { get, put } from "@/lib/api";
import type { Routing } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const CAPS = ["fast_classification", "repository_reasoning", "planning", "code_generation", "failure_diagnosis", "independent_review"];

export default function RoutingPage() {
  return <RequireOrg member><RoutingView /></RequireOrg>;
}

function RoutingView() {
  const { orgId, isAdmin, catalog } = useSession();
  const toast = useToast();
  const confirm = useConfirm();
  const routing = useApi((s) => get<Routing>(`/organizations/${orgId}/model-routing`, undefined, { signal: s }), [orgId]);
  const [busy, setBusy] = useState<"save" | "reset" | null>(null);
  const r = routing.data;

  async function save(payload: Record<string, string> | null, kind: "save" | "reset") {
    setBusy(kind);
    try {
      routing.setData(await put<Routing>(`/organizations/${orgId}/model-routing`, { routing: payload }));
      toast(payload ? "Routing saved" : "Routing reset to platform defaults");
    } catch (e) { toast((e as Error).message, true); }
    finally { setBusy(null); }
  }

  function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const out: Record<string, string> = {};
    for (const cap of CAPS) { const v = String(fd.get(cap) || "").trim(); if (v) out[cap] = v; }
    save(out, "save");
  }

  return (
    <>
      <PageHeader
        title="Model routing"
        description={<>Choose which model runs each step, as <code className="code">provider:model</code>. Leave a field empty to use the platform default. Use a different provider for <code className="code">independent_review</code> than for <code className="code">code_generation</code> for a truly independent review.</>}
      />
      {routing.error && !r ? <ErrorBlock error={routing.error} onRetry={() => routing.reload()} /> : !r ? <LoadingBlock /> : (
        <div className="space-y-6">
          {!isAdmin && <Alert tone="info">Only admins and owners can change routing. You can see the current settings.</Alert>}
          {r.warnings.length > 0 && (
            <Alert tone="warn" title="Check these settings">
              <ul className="list-disc pl-5">{r.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
            </Alert>
          )}
          <form onSubmit={onSubmit} key={JSON.stringify(r.overrides)}>
            <Card
              padded={false}
              actions={isAdmin && (
                <>
                  <Button busy={busy === "reset"} disabled={!!busy} onClick={async () => {
                    if (await confirm({ title: "Reset routing?", message: "Reset every step to the platform default model?", confirmLabel: "Reset routing" })) save(null, "reset");
                  }}>Reset to defaults</Button>
                  <Button type="submit" variant="primary" busy={busy === "save"} disabled={!!busy}>Save routing</Button>
                </>
              )}
              title="Steps"
            >
              <Table head={["Step", "Override", "Model in use"]}>
                {CAPS.map((cap) => (
                  <tr key={cap}>
                    <Td className="max-w-xs">
                      <code className="code">{cap}</code>
                      {catalog?.capabilities[cap] && <div className="mt-1 text-xs text-muted">{catalog.capabilities[cap]}</div>}
                    </Td>
                    <Td className="min-w-64">
                      <input
                        name={cap} defaultValue={r.overrides[cap] ?? ""} disabled={!isAdmin} list="model-suggestions"
                        placeholder="Platform default" spellCheck={false} autoComplete="off" aria-label={`Override for ${cap}`}
                        className="input font-mono"
                      />
                    </Td>
                    <Td>
                      <code className="code">{r.effective[cap]}</code>
                      <div className="mt-1 text-xs text-muted">{r.overrides[cap] ? "override" : "platform default"}</div>
                    </Td>
                  </tr>
                ))}
              </Table>
            </Card>
          </form>
          <datalist id="model-suggestions">
            {catalog?.providers.flatMap((p) => p.example_models.map((m) => <option key={`${p.name}:${m}`} value={`${p.name}:${m}`} />))}
          </datalist>
        </div>
      )}
    </>
  );
}
