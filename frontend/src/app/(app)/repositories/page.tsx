"use client";

import Link from "next/link";
import { RequireOrg } from "@/components/app-shell";
import { GitHubMark } from "@/components/github-mark";
import { useSession } from "@/components/session";
import { Badge, Card, PageHeader, Table, TableMessage, Td } from "@/components/ui";
import { get } from "@/lib/api";
import type { Repository } from "@/lib/types";
import { useApi } from "@/lib/use-api";

export default function RepositoriesPage() {
  return <RequireOrg><Repositories /></RequireOrg>;
}

function Repositories() {
  const { orgId } = useSession();
  const repos = useApi((s) => get<Repository[]>("/repositories", { organization_id: orgId }, { signal: s }), [orgId]);

  return (
    <>
      <PageHeader
        title="Repositories"
        description="Repositories DevPilot can work on, from your connected GitHub accounts."
        actions={
          <Link href="/github" className="inline-flex h-9 items-center gap-2 rounded-md border border-border bg-surface px-3 text-sm font-medium hover:bg-surface-2">
            <GitHubMark /> Manage GitHub connections
          </Link>
        }
      />
      <Card padded={false}>
        <Table head={["Repository", "Default branch", "Status", ""]}>
          <TableMessage cols={4} loading={repos.loading && !repos.data} error={repos.error} empty={repos.data?.length === 0}>
            No repositories yet. <Link href="/github" className="link">Connect a GitHub account</Link> and give the App access to at least one repository.
          </TableMessage>
          {repos.data?.map((r) => (
            <tr key={r.id}>
              <Td>
                <Link href={`/repositories/${r.id}`} className="font-medium hover:text-accent">{r.full_name}</Link>
                <a href={`https://github.com/${r.full_name}`} target="_blank" rel="noopener noreferrer" className="ml-2 text-xs text-muted hover:text-fg">GitHub ↗</a>
              </Td>
              <Td><code className="code">{r.default_branch}</code></Td>
              <Td>{r.enabled ? <Badge tone="ok" dot>enabled</Badge> : <Badge dot>disabled</Badge>}</Td>
              <Td className="text-right">
                <div className="flex justify-end gap-3 text-sm">
                  <Link href={`/repositories/${r.id}#run`} className="link">Run</Link>
                  <Link href={`/repositories/${r.id}#review`} className="link">Review PR</Link>
                  <Link href={`/repositories/${r.id}#settings`} className="link">Settings</Link>
                  <Link href={`/tasks?repo=${r.id}`} className="link">Tasks</Link>
                </div>
              </Td>
            </tr>
          ))}
        </Table>
      </Card>
    </>
  );
}
