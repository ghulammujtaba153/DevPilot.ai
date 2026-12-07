"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";
import { RequireOrg } from "@/components/app-shell";
import { useConfirm, useToast } from "@/components/feedback";
import { useSession } from "@/components/session";
import { ActionButton, Alert, Badge, Button, Card, ExternalLink, Field, PageHeader, Table, TableMessage, Td } from "@/components/ui";
import { del, get, post, put } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { Credential, Routing } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export default function CredentialsPage() {
  return <RequireOrg admin><Credentials /></RequireOrg>;
}

function Credentials() {
  const { orgId, catalog } = useSession();
  const toast = useToast();
  const confirm = useConfirm();
  const creds = useApi((s) => get<Credential[]>(`/organizations/${orgId}/credentials`, undefined, { signal: s }), [orgId]);
  const [provider, setProvider] = useState("");
  const [busy, setBusy] = useState(false);

  const spec = catalog?.providers.find((p) => p.name === (provider || catalog.providers[0]?.name));
  const label = (name: string) => catalog?.providers.find((p) => p.name === name)?.label ?? name;
  const missing = (creds.data ?? []).filter((c) => c.required_by_routing && !c.effective_source);

  async function onSubmit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!spec) return;
    const form = e.currentTarget;
    const fd = new FormData(form);
    const body: Record<string, unknown> = { api_key: String(fd.get("api_key") || ""), verify: fd.get("verify") === "on" };
    if (fd.get("base_url")) body.base_url = fd.get("base_url");
    setBusy(true);
    try {
      await put(`/organizations/${orgId}/credentials/${spec.name}`, body);
      (form.elements.namedItem("api_key") as HTMLInputElement).value = ""; // never keep the key in the DOM
      const routing = await get<Routing>(`/organizations/${orgId}/model-routing`);
      const routed = Object.values(routing.effective).some((m) => m.startsWith(spec.name + ":"));
      toast(routed ? `${spec.label} key saved` : `${spec.label} key saved. Now choose its models in Model routing.`);
      await creds.reload(true);
    } catch (err) {
      (form.elements.namedItem("api_key") as HTMLInputElement).value = "";
      toast((err as Error).message, true);
    } finally { setBusy(false); }
  }

  return (
    <>
      <PageHeader
        title="Model keys"
        description="Bring your own AI provider keys. Keys are encrypted at rest, never shown again after saving (only a short hint), and used only for this organization's tasks."
      />
      <div className="space-y-6">
        {missing.length > 0 && (
          <Alert tone="bad" title="Tasks will stop">
            Model routing uses {missing.map((c) => label(c.provider)).join(", ")} but no key is configured. Add a key below or change{" "}
            <Link href="/routing" className="font-medium underline">Model routing</Link>.
          </Alert>
        )}

        <Card title="Providers" padded={false}>
          <Table head={["Provider", "Key", "Status", "Used by routing", "Source", ""]}>
            <TableMessage cols={6} loading={creds.loading && !creds.data} error={creds.error} empty={creds.data?.length === 0}>No providers are available.</TableMessage>
            {creds.data?.map((c) => (
              <tr key={c.provider}>
                <Td className="font-medium">{label(c.provider)}</Td>
                <Td>{c.key_hint ? <code className="code">{c.key_hint}</code> : <span className="text-muted">—</span>}</Td>
                <Td>
                  {c.configured
                    ? <Badge tone={c.status === "verified" ? "ok" : c.status === "failed" ? "bad" : "warn"} dot>{c.status}</Badge>
                    : <Badge dot>not set</Badge>}
                  {c.last_verified_at && <div className="mt-1 text-xs text-muted">verified {fmtDate(c.last_verified_at)}</div>}
                </Td>
                <Td>{c.required_by_routing ? "Yes" : <span className="text-muted">No</span>}</Td>
                <Td>
                  {c.effective_source === "organization" ? <Badge tone="ok">your key</Badge>
                    : c.effective_source === "platform" ? <Badge tone="info">platform key</Badge>
                    : c.required_by_routing ? <Badge tone="bad" dot>missing</Badge> : <span className="text-muted">—</span>}
                </Td>
                <Td className="text-right">
                  {c.configured && (
                    <div className="flex justify-end gap-1.5">
                      <ActionButton size="sm" onAction={async () => {
                        try { await post(`/organizations/${orgId}/credentials/${c.provider}/verify`); toast(`${label(c.provider)} key verified`); }
                        catch (e) { toast((e as Error).message, true); }
                        await creds.reload(true);
                      }}>Verify</ActionButton>
                      <ActionButton size="sm" variant="danger" onAction={async () => {
                        if (!(await confirm({ title: "Remove key?", message: `Remove the ${label(c.provider)} key? Tasks routed to ${label(c.provider)} will stop until a key is added again.`, confirmLabel: "Remove key" }))) return;
                        try { await del(`/organizations/${orgId}/credentials/${c.provider}`); toast(`${label(c.provider)} key removed`); await creds.reload(true); }
                        catch (e) { toast((e as Error).message, true); }
                      }}>Remove</ActionButton>
                    </div>
                  )}
                </Td>
              </tr>
            ))}
          </Table>
        </Card>

        <Card title="Add or replace a key" description="Saving a key for a provider that already has one replaces it.">
          {!catalog ? <p className="text-sm text-muted">Loading providers…</p> : (
            <form onSubmit={onSubmit} className="grid gap-5 lg:grid-cols-2">
              <div className="space-y-4">
                <Field label="Provider" htmlFor="provider">
                  <select id="provider" className="input" value={spec?.name ?? ""} onChange={(e) => setProvider(e.target.value)}>
                    {catalog.providers.map((p) => <option key={p.name} value={p.name}>{p.label}</option>)}
                  </select>
                </Field>
                <Field label="API key" htmlFor="api_key">
                  <input id="api_key" name="api_key" type="password" required autoComplete="off" spellCheck={false}
                    className="input font-mono" placeholder={spec?.key_format ? `Paste key (${spec.key_format})` : "Paste key"} />
                </Field>
                {spec && spec.allowed_base_urls.filter((u) => u !== spec.default_base_url).length > 0 && (
                  <Field label="Endpoint" htmlFor="base_url">
                    <select id="base_url" name="base_url" className="input" defaultValue="" key={spec.name}>
                      <option value="">Default endpoint</option>
                      {spec.allowed_base_urls.filter((u) => u !== spec.default_base_url).map((u) => <option key={u} value={u}>{u}</option>)}
                    </select>
                  </Field>
                )}
                <label className="flex items-center gap-2 text-sm">
                  <input type="checkbox" name="verify" defaultChecked className="size-4 accent-[var(--color-accent)]" />
                  Verify the key with the provider before saving
                </label>
                <Button type="submit" variant="primary" busy={busy}>Save key</Button>
              </div>
              {spec && (
                <div className="space-y-2 rounded-lg bg-surface-2 p-4 text-sm">
                  <div><b>{spec.label}:</b> create a key at <ExternalLink href={spec.key_url}>{spec.key_url.replace(/^https?:\/\//, "")}</ExternalLink></div>
                  {spec.key_format && <div className="text-muted">Format: {spec.key_format}</div>}
                  <div className="text-muted">
                    Then route steps to models like{" "}
                    {spec.example_models.map((m, i) => <span key={m}>{i > 0 && ", "}<code className="code">{spec.name}:{m}</code></span>)} in{" "}
                    <Link href="/routing" className="link">Model routing</Link>.
                  </div>
                  {spec.notes && <div className="text-muted">{spec.notes}</div>}
                </div>
              )}
            </form>
          )}
        </Card>
      </div>
    </>
  );
}
