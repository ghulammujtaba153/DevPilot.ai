"use client";

import { type FormEvent, useState } from "react";
import { useConfirm, useToast } from "@/components/feedback";
import { useSession } from "@/components/session";
import { ActionButton, Badge, Button, Card, Field, PageHeader, RoleBadge, SecretBox, Table, TableMessage, Td } from "@/components/ui";
import { api, del, get, post, put } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import type { AcceptResult, ApiToken, ApiTokenCreated, Me, NotificationPref } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export default function AccountPage() {
  const { me, refreshMe, setOrgId } = useSession();
  const toast = useToast();
  const confirm = useConfirm();
  const tokens = useApi((s) => get<ApiToken[]>("/me/tokens", undefined, { signal: s }), []);
  const [created, setCreated] = useState<ApiTokenCreated | null>(null);
  const [busy, setBusy] = useState<"token" | "invite" | "password" | "profile" | null>(null);

  async function onCreate(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    setBusy("token");
    try {
      const r = await post<ApiTokenCreated>("/me/tokens", { name: String(new FormData(form).get("name") || "token") });
      setCreated(r); form.reset(); await tokens.reload(true);
    } catch (err) { toast((err as Error).message, true); }
    finally { setBusy(null); }
  }

  async function onAccept(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    setBusy("invite");
    try {
      const r = await post<AcceptResult>("/invites/accept", { code: String(new FormData(form).get("code") || "").trim() });
      form.reset();
      await refreshMe(r.organization_id);
      setOrgId(r.organization_id);
      toast(`Invite accepted. You joined as ${r.role}.`);
    } catch (err) { (form.elements.namedItem("code") as HTMLInputElement).value = ""; toast((err as Error).message, true); }
    finally { setBusy(null); }
  }

  async function onPassword(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    if (fd.get("new_password") !== fd.get("confirm")) { toast("The two passwords don't match.", true); return; }
    setBusy("password");
    try {
      await put("/me/password", { current_password: fd.get("current_password") || null, new_password: fd.get("new_password") });
      form.reset(); await refreshMe();
      toast(me?.has_password ? "Password changed" : "Password set. You can now log in with your email.");
    } catch (err) { toast((err as Error).message, true); }
    finally { setBusy(null); }
  }

  async function onProfile(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setBusy("profile");
    try {
      await api<Me>("PATCH", "/me", { display_name: new FormData(e.currentTarget).get("display_name") });
      await refreshMe(); toast("Profile saved");
    } catch (err) { toast((err as Error).message, true); }
    finally { setBusy(null); }
  }

  if (!me) return null;
  return (
    <>
      <PageHeader title="Account & tokens" description="Your profile, organizations and personal API tokens." />
      <div className="space-y-6">
        <div className="grid gap-6 lg:grid-cols-2">
          <Card title="Profile">
            <form onSubmit={onProfile} className="space-y-4">
              <Field label="Email" htmlFor="me-email"><input id="me-email" value={me.email} disabled className="input" /></Field>
              <Field label="Name" htmlFor="display_name">
                <input id="display_name" name="display_name" defaultValue={me.display_name ?? ""} maxLength={200} autoComplete="name" className="input" key={me.display_name ?? ""} />
              </Field>
              <Button type="submit" busy={busy === "profile"}>Save profile</Button>
            </form>
            <div className="mt-5 border-t border-border pt-4">
              <div className="mb-2 text-sm text-muted">Organizations</div>
              {me.organizations.length === 0 ? <span className="text-sm text-muted">None yet: accept an invite.</span> : (
                <ul className="space-y-1.5 text-sm">
                  {me.organizations.map((o) => (
                    <li key={o.organization_id} className="flex items-center justify-between gap-2 rounded-md bg-surface-2 px-3 py-2">
                      <span className="font-medium">{o.name}</span><RoleBadge role={o.role} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Card>

          <Card title={me.has_password ? "Change password" : "Set a password"}
            description={me.has_password ? undefined : "Your account has no password yet. Set one to log in with your email instead of a token."}>
            <form onSubmit={onPassword} className="space-y-4">
              {me.has_password && (
                <Field label="Current password" htmlFor="current_password">
                  <input id="current_password" name="current_password" type="password" required autoComplete="current-password" className="input" />
                </Field>
              )}
              <Field label="New password" htmlFor="new_password" hint="At least 8 characters.">
                <input id="new_password" name="new_password" type="password" required minLength={8} maxLength={200} autoComplete="new-password" className="input" />
              </Field>
              <Field label="Confirm new password" htmlFor="confirm">
                <input id="confirm" name="confirm" type="password" required minLength={8} maxLength={200} autoComplete="new-password" className="input" />
              </Field>
              <Button type="submit" variant="primary" busy={busy === "password"}>{me.has_password ? "Change password" : "Set password"}</Button>
            </form>
          </Card>

        </div>

        <div>
          <Card title="Accept an invite" description="Joining another organization with your existing account? Paste the invite code here.">
            <form onSubmit={onAccept} className="flex flex-wrap items-end gap-3">
              <div className="min-w-64 flex-1">
                <Field label="Invite code" htmlFor="code">
                  <input id="code" name="code" required minLength={10} autoComplete="off" spellCheck={false} className="input font-mono" />
                </Field>
              </div>
              <Button type="submit" busy={busy === "invite"}>Accept invite</Button>
            </form>
          </Card>
        </div>

        <NotificationPrefsCard />

        <Card title="API tokens" description="For scripts and CI: call the DevPilot API with Authorization: Bearer <token>. Treat tokens like passwords. Browser log-ins appear here as &quot;web session&quot;.">
          <form onSubmit={onCreate} className="flex flex-wrap items-end gap-3">
            <div className="min-w-64 flex-1">
              <Field label="Token name" htmlFor="name"><input id="name" name="name" required maxLength={100} placeholder="e.g. laptop, CI" className="input" /></Field>
            </div>
            <Button type="submit" variant="primary" busy={busy === "token"}>Create token</Button>
          </form>
          {created && (
            <div className="mt-4">
              <SecretBox label="New token. It is shown only once: copy it now and store it somewhere safe." value={created.token} onDismiss={() => setCreated(null)} />
            </div>
          )}
          <div className="-mx-5 -mb-5 mt-5 border-t border-border">
            <Table head={["Name", "Created", "Status", ""]}>
              <TableMessage cols={4} loading={tokens.loading && !tokens.data} error={tokens.error} empty={tokens.data?.length === 0}>No tokens yet.</TableMessage>
              {tokens.data?.map((t) => (
                <tr key={t.id}>
                  <Td className="font-medium">{t.name}</Td>
                  <Td className="whitespace-nowrap text-muted">{fmtDate(t.created_at)}</Td>
                  <Td>{t.revoked_at ? <Badge dot>revoked</Badge> : <Badge tone="ok" dot>active</Badge>}</Td>
                  <Td className="text-right">
                    {!t.revoked_at && (
                      <ActionButton size="sm" variant="danger" onAction={async () => {
                        if (!(await confirm({ title: "Revoke token?", message: `Revoke "${t.name}"? Anything using it will stop working${tokens.data?.filter((x) => !x.revoked_at).length === 1 ? ", including this session if it's the token you signed in with" : ""}.`, confirmLabel: "Revoke token" }))) return;
                        try { await del(`/me/tokens/${t.id}`); toast("Token revoked"); await tokens.reload(true); }
                        catch (e) { toast((e as Error).message, true); }
                      }}>Revoke</ActionButton>
                    )}
                  </Td>
                </tr>
              ))}
            </Table>
          </div>
        </Card>
      </div>
    </>
  );
}

function NotificationPrefsCard() {
  const toast = useToast();
  const prefs = useApi((s) => get<NotificationPref[]>("/me/notification-preferences", undefined, { signal: s }), []);
  async function toggle(key: string, enabled: boolean) {
    try {
      prefs.setData(await put<NotificationPref[]>("/me/notification-preferences", { prefs: { [key]: enabled } }));
    } catch (e) { toast((e as Error).message, true); }
  }
  return (
    <div id="notifications" className="scroll-mt-20">
      <Card title="Notifications" description="Shown under the bell at the top of the dashboard, for the organizations you belong to.">
        {!prefs.data ? <div className="text-sm text-muted">Loading…</div> : (
          <ul className="space-y-3">
            {prefs.data.map((p) => (
              <li key={p.key}>
                <label className="flex items-center gap-3 text-sm">
                  <input type="checkbox" className="size-4 accent-[var(--color-accent)]" checked={p.enabled}
                    onChange={(e) => toggle(p.key, e.target.checked)} />
                  {p.label}
                </label>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
