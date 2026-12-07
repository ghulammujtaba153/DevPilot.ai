// Mirrors the FastAPI response models in app/api/routes/*.py

export type Role = "viewer" | "member" | "admin" | "owner";
export const ROLES: Role[] = ["viewer", "member", "admin", "owner"];
export const ROLE_RANK: Record<Role, number> = { viewer: 0, member: 1, admin: 2, owner: 3 };

export interface Membership { organization_id: string; name: string; role: Role }
export interface Me { id: string; email: string; display_name: string | null; has_password: boolean; organizations: Membership[] }

export interface ApiToken { id: string; name: string; created_at: string; revoked_at: string | null }
export interface ApiTokenCreated extends ApiToken { token: string }

export interface ProviderSpec {
  name: string; label: string; key_url: string; key_format: string; example_models: string[];
  notes: string; default_base_url: string; allowed_base_urls: string[];
}
export interface Catalog {
  providers: ProviderSpec[];
  capabilities: Record<string, string>;
  default_routing: Record<string, string>;
}

export interface Credential {
  provider: string; configured: boolean; key_hint: string | null; base_url: string | null;
  status: string | null; last_verified_at: string | null; updated_at: string | null;
  required_by_routing: boolean; effective_source: "organization" | "platform" | null;
}
export interface Routing { overrides: Record<string, string>; effective: Record<string, string>; warnings: string[] }

export interface Member { user_id: string; email: string; display_name: string | null; role: Role }
export interface Invite {
  id: string; email: string; role: Role; expires_at: string; accepted_at: string | null; revoked_at: string | null;
}
export interface InviteCreated extends Invite { code: string }
export interface AcceptResult { organization_id: string; role: Role; token: string | null }

export interface Repository { id: string; organization_id: string; installation_id: string; full_name: string; default_branch: string; enabled: boolean }

export type TaskStatus =
  | "queued" | "running" | "analyzing" | "planning" | "implementing" | "testing" | "reviewing" | "repairing"
  | "pr_created" | "completed" | "failed" | "cancelled" | "needs_human_attention";

export const ACTIVE_STATUSES: TaskStatus[] =
  ["running", "analyzing", "planning", "implementing", "testing", "reviewing", "repairing"];
export const RETRYABLE_STATUSES: TaskStatus[] = ["failed", "needs_human_attention", "cancelled"];
export const ALL_STATUSES: TaskStatus[] = ["queued", ...ACTIVE_STATUSES, "pr_created", "completed",
  "failed", "cancelled", "needs_human_attention"];

export interface TestResult {
  kind: string; command?: string[] | null; outcome: string; exit_code?: number | null; duration_seconds?: number | null;
}
export interface ReviewFinding {
  severity: "blocking" | "major" | "minor" | "info"; category: string; path: string;
  line_start: number; line_end: number; message: string; suggestion: string; source?: string;
}
export interface Review { verdict: "approve" | "request_changes"; issue_addressed: boolean; summary: string; findings: ReviewFinding[] }

export interface TaskSummary {
  final_report?: string;
  review_url?: string;
  test_results?: TestResult[];
  review?: Review;
  review_verdict?: string;
  changed_files?: string[];
  diff_stats?: { files: number; added: number; removed: number };
}

export interface Task {
  id: string; organization_id: string; repository_id: string; repository: string; kind: "issue" | "pr_review";
  issue_number: number; issue_title: string; issue_url: string | null; requested_by: string | null; status: TaskStatus; status_reason: string | null;
  base_sha: string | null; head_sha: string | null; branch_name: string | null; pr_url: string | null;
  repair_attempt: number; created_at: string; completed_at: string | null; summary: TaskSummary;
}
export interface TaskEvent { id: string; event_type: string; message: string; metadata: Record<string, unknown>; created_at: string }

export interface UsageNumbers { input_tokens: number; output_tokens: number; cost_usd: number; execution_seconds: number; tasks: number }
export interface Usage {
  organization_id: string; since: string | null; total: UsageNumbers;
  by_repository: (UsageNumbers & { repository_id: string; repository: string | null })[];
  by_model: (UsageNumbers & { provider: string | null; model: string })[];
  by_task: (UsageNumbers & { task_id: string })[];
}

export interface Health { status: "ok" | "degraded"; database: string; kill_switch: boolean }

export interface GitHubInstallation {
  id: string; github_installation_id: number | null; auth_type: "token" | "app" | string; token_hint: string | null; token_login: string | null;
  account_login: string | null; account_type: "User" | "Organization" | string | null;
  suspended: boolean; repositories: number; manage_url: string;
}
export interface GitHubSetupItem { key: string; label: string; ok: boolean }
export interface GitHubConnections {
  app_configured: boolean; connect_available: boolean; token_connect_available: boolean; install_page_url: string | null;
  app_slug: string | null; callback_path: string;
  setup: GitHubSetupItem[]; installations: GitHubInstallation[];
}

export interface RepoSettings {
  repository_id: string; full_name: string; default_branch: string; enabled: boolean;
  trigger_label: string; default_trigger_label: string; review_label: string; pr_reviews_enabled: boolean;
  commands: { test: string | null; lint: string | null; typecheck: string | null };
  protected_paths: string[]; platform_protected_paths: string[];
}
export interface GhItem {
  number: number; title: string; url: string | null; author: string | null; labels: string[];
  updated_at: string | null; draft: boolean; head: string | null; base: string | null;
}
export interface AppNotification {
  id: string; organization_id: string; task_id: string | null; kind: string; title: string; body: string;
  link: string | null; read: boolean; created_at: string;
}
export interface NotificationList { unread: number; items: AppNotification[] }
export interface NotificationPref { key: string; label: string; enabled: boolean }
