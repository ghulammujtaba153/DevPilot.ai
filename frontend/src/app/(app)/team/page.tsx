"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";
import { RequireOrg } from "@/components/app-shell";
import { useConfirm, useToast } from "@/components/feedback";
import { useSession } from "@/components/session";
import { ActionButton, Badge, Button, Card, Field, PageHeader, RoleBadge, SecretBox, Table, TableMessage, Td, type Tone } from "@/components/ui";
import { del, get, post, put } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { type Invite, type InviteCreated, type Member, type Role, ROLES } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export default function TeamPage() {
  return <RequireOrg><Team /></RequireOrg>;
}

function inviteState(i: Invite): { label: string; tone: Tone } {
  if (i.accepted_at) return { label: "accepted", tone: "ok" };
  if (i.revoked_at) return { label: "revoked", tone: "neutral" };
  if (new Date(i.expires_at) < new Date()) return { label: "expired", tone: "neutral" };
  return { label: "pending", tone: "warn" };
}

function Team() {
  const { orgId, org, me, role, isAdmin, refreshMe } = useSession();
  const router = useRouter();
  const toast = useToast();
  const confirm = useConfirm();
  const members = useApi((s) => get<Member[]>(`/organizations/${orgId}/members`, undefined, { signal: s }), [orgId]);
  const invites = useApi((s) => get<Invite[]>(`/organizations/${orgId}/invites`, undefined, { signal: s }), [orgId], { enabled: isAdmin });
  const [created, setCreated] = useState<InviteCreated | null>(null);
  const [busy, setBusy] = useState(false);
  const grantable = ROLES.filter((r) => r !== "owner" || role === "owner");

  async function changeRole(m: Member, newRole: Role) {
    try { await put(`/organizations/${orgId}/members/${m.user_id}`, { role: newRole }); toast(`${m.email} is now ${newRole}`); }
    catch (e) { toast((e as Error).message, true); }
    await members.reload(true);
  }

  async function remove(m: Member) {
    const self = m.user_id === me?.id;
    const ok = await confirm(self
      ? { title: "Leave organization?", message: `Leave ${org?.name}? You will lose access until someone invites you again.`, confirmLabel: "Leave" }
      : { title: "Remove member?", message: `Remove ${m.email} from ${org?.name}?`, confirmLabel: "Remove" });
    if (!ok) return;
    try {
      await del(`/organizations/${orgId}/members/${m.user_id}`);
      if (self) { toast("You left the organization"); await refreshMe(); router.push("/dashboard"); return; }
      toast("Member removed"); await members.reload(true);
    } catch (e) { toast((e as Error).message, true); }
  }

  async function onInvite(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const fd = new FormData(form);
    setBusy(true);
    try {
      const r = await post<InviteCreated>(`/organizations/${orgId}/invites`, { email: fd.get("email"), role: fd.get("role") });
      setCreated(r); form.reset(); await invites.reload(true);
    } catch (err) { toast((err as Error).message, true); }
    finally { setBusy(false); }
  }

  return (
    <>
      <PageHeader title="Team" description={`People who can see and manage ${org?.name ?? "this organization"}. Viewers can read, members can cancel and retry tasks, admins manage keys, routing and people, owners can manage other owners.`} />
      <div className="space-y-6">
        <Card title="Members" padded={false}>
          <Table head={["Person", "Role", ""]}>
            <TableMessage cols={3} loading={members.loading && !members.data} error={members.error} empty={members.data?.length === 0}>No members yet.</TableMessage>
            {members.data?.map((m) => {
              const self = m.user_id === me?.id;
              return (
                <tr key={m.user_id}>
                  <Td>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{m.display_name || m.email}</span>
                      {self && <Badge tone="info">you</Badge>}
                    </div>
                    {m.display_name && <div className="text-xs text-muted">{m.email}</div>}
                  </Td>
                  <Td>
                    {isAdmin && !self && (m.role !== "owner" || role === "owner") ? (
                      <select aria-label={`Role for ${m.email}`} className="input w-auto py-1.5" value={m.role} onChange={(e) => changeRole(m, e.target.value as Role)}>
                        {grantable.map((r) => <option key={r} value={r}>{r}</option>)}
                      </select>
                    ) : <RoleBadge role={m.role} />}
                  </Td>
                  <Td className="text-right">
                    {(isAdmin || self) && <ActionButton size="sm" variant="danger" onAction={() => remove(m)}>{self ? "Leave" : "Remove"}</ActionButton>}
                  </Td>
                </tr>
              );
            })}
          </Table>
        </Card>

        {isAdmin && (
          <>
            <Card title="Invite someone" description="They get a one-time code that expires in 7 days. Send it privately; they redeem it on the sign-in page.">
              <form onSubmit={onInvite} className="flex flex-wrap items-end gap-3">
                <div className="min-w-64 flex-1">
                  <Field label="Email" htmlFor="email"><input id="email" name="email" type="email" required className="input" autoComplete="off" /></Field>
                </div>
                <Field label="Role" htmlFor="role">
                  <select id="role" name="role" defaultValue="member" className="input w-auto">
                    {grantable.map((r) => <option key={r} value={r}>{r}</option>)}
                  </select>
                </Field>
                <Button type="submit" variant="primary" busy={busy}>Create invite</Button>
              </form>
              {created && (
                <div className="mt-4">
                  <SecretBox
                    label={<>Invite code for <b>{created.email}</b>. It is shown only once and expires {fmtDate(created.expires_at)}.</>}
                    value={created.code}
                    onDismiss={() => setCreated(null)}
                  />
                </div>
              )}
            </Card>

            <Card title="Invites" padded={false}>
              <Table head={["Email", "Role", "Status", "Expires", ""]}>
                <TableMessage cols={5} loading={invites.loading && !invites.data} error={invites.error} empty={invites.data?.length === 0}>No invites yet.</TableMessage>
                {invites.data?.map((i) => {
                  const st = inviteState(i);
                  return (
                    <tr key={i.id}>
                      <Td>{i.email}</Td>
                      <Td><RoleBadge role={i.role} /></Td>
                      <Td><Badge tone={st.tone} dot>{st.label}</Badge></Td>
                      <Td className="whitespace-nowrap text-muted">{fmtDate(i.expires_at)}</Td>
                      <Td className="text-right">
                        {st.label === "pending" && (
                          <ActionButton size="sm" variant="danger" onAction={async () => {
                            if (!(await confirm({ title: "Revoke invite?", message: `Revoke the invite for ${i.email}? The code will stop working.`, confirmLabel: "Revoke invite" }))) return;
                            try { await del(`/organizations/${orgId}/invites/${i.id}`); toast("Invite revoked"); await invites.reload(true); }
                            catch (e) { toast((e as Error).message, true); }
                          }}>Revoke</ActionButton>
                        )}
                      </Td>
                    </tr>
                  );
                })}
              </Table>
            </Card>
          </>
        )}
      </div>
    </>
  );
}
