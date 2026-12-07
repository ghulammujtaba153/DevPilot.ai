"""Application configuration.

All secrets come from the environment (or a secrets manager that populates it).
Nothing secret is ever hard-coded or passed into the sandbox.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_ROUTING = {
    "fast_classification": "anthropic:claude-haiku-5-5",
    "repository_reasoning": "anthropic:claude-opus-5-5",
    "planning": "anthropic:claude-opus-5-5",
    "code_generation": "anthropic:claude-opus-5-5",
    "failure_diagnosis": "anthropic:claude-sonnet-5-5",
    "independent_review": "anthropic:claude-sonnet-5-5",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DEVPILOT_", env_file=".env", extra="ignore", populate_by_name=True)

    environment: str = "development"
    # Neon's `neon env pull` / `neon deploy` write DATABASE_URL (pooled, for the API/worker) and
    # DATABASE_URL_UNPOOLED (direct, for migrations); the DEVPILOT_ names win when both are set.
    database_url: str = Field(default="sqlite+pysqlite:///./devpilot.db",
                              validation_alias=AliasChoices("DEVPILOT_DATABASE_URL", "DATABASE_URL"))
    migration_database_url: str | None = Field(
        default=None, validation_alias=AliasChoices("DEVPILOT_MIGRATION_DATABASE_URL", "DATABASE_URL_UNPOOLED"))
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # GitHub App
    github_app_id: str = ""
    github_private_key_path: Path | None = None
    github_private_key: SecretStr | None = None
    github_webhook_secret: SecretStr = SecretStr("")
    github_api_url: str = "https://api.github.com"
    github_trigger_label: str = "devpilot"
    # Token connections have no webhooks: the worker checks their repositories for labeled issues this often.
    github_poll_seconds: float = 60.0
    github_bot_name: str = "devpilot-ai[bot]"
    github_issue_actions: list[str] = Field(default_factory=lambda: ["opened", "reopened", "labeled"])
    # "Connect GitHub" from the dashboard: the App's OAuth client credentials (App settings → General) are used to
    # confirm that the person connecting really has access to the installation they are linking.
    github_client_id: str = ""
    github_client_secret: SecretStr = SecretStr("")
    github_web_url: str = "https://github.com"  # GitHub Enterprise Server: https://<host>
    github_app_slug: str = ""  # optional; read from the GitHub API when empty
    max_webhook_body_bytes: int = 1_000_000

    # Model providers
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    qwen_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    qwen_base_url: str = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    model_routing: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_ROUTING))
    # Per-organization credentials (users add their own keys; spec: tenant isolation).
    # Comma-separated base64url 32-byte keys; the FIRST encrypts, all decrypt (rotation).
    # Generate: python scripts/admin.py gen-encryption-key
    credentials_encryption_keys: SecretStr | None = None
    # Fall back to the platform keys above when an organization has not added its own.
    # None = allowed in development/test only; set explicitly in production (usually false).
    allow_platform_credentials: bool | None = None
    # EXTRA base URLs per provider beyond the defaults in app/providers/registry.py (e.g. an Azure
    # OpenAI or self-hosted gateway you trust). Users can only pick from this allowlist (SSRF guard).
    allowed_provider_base_urls: dict[str, list[str]] = Field(default_factory=dict)
    # Self-service sign-up: anyone can create an account + their own organization (they become its owner).
    # Set false for invite-only deployments; email/password login still works for existing accounts.
    allow_signup: bool = True
    model_timeout_seconds: float = 120.0
    model_max_retries: int = 2

    # Sandbox
    sandbox_backend: str = "docker"  # docker | local
    sandbox_image: str = "devpilot-sandbox:latest"
    workspace_root: Path = Path("./.workspaces")
    sandbox_cpus: float = 2.0
    sandbox_memory: str = "2g"
    sandbox_pids_limit: int = 256
    sandbox_command_timeout_seconds: int = 600
    sandbox_output_limit_bytes: int = 200_000
    sandbox_network: str = "none"

    # Budgets / policy
    max_repair_attempts: int = 2
    max_replan_attempts: int = 1
    task_time_budget_seconds: int = 1800
    task_token_budget: int = 400_000
    max_changed_files: int = 20
    max_diff_lines: int = 1500
    protected_paths: list[str] = Field(
        default_factory=lambda: [
            ".github/workflows/",
            ".github/actions/",
            ".git/",
            "CODEOWNERS",
            ".github/CODEOWNERS",
            ".env",
            "*.pem",
            "*.key",
        ]
    )

    # Worker
    worker_poll_seconds: float = 2.0
    worker_lease_seconds: int = 300

    # Kill switch
    global_kill_switch: bool = False

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _sqlalchemy_driver(cls, v: str | None) -> str | None:
        """Neon hands out libpq URLs (postgresql://); SQLAlchemy needs the psycopg 3 driver named."""
        if v:
            for prefix in ("postgresql://", "postgres://"):
                if v.startswith(prefix):
                    return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("sandbox_backend")
    @classmethod
    def _check_backend(cls, v: str) -> str:
        if v not in {"docker", "local"}:
            raise ValueError("sandbox_backend must be 'docker' or 'local'")
        return v

    def github_private_key_pem(self) -> str:
        if self.github_private_key is not None:
            return self.github_private_key.get_secret_value()
        if self.github_private_key_path and self.github_private_key_path.exists():
            return self.github_private_key_path.read_text()
        raise RuntimeError("GitHub App private key is not configured")

    @property
    def platform_credentials_enabled(self) -> bool:
        if self.allow_platform_credentials is not None:
            return self.allow_platform_credentials
        return self.environment in {"development", "test"}

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")


@lru_cache
def get_settings() -> Settings:
    return Settings()
