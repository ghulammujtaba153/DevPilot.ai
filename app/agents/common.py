from __future__ import annotations

from dataclasses import dataclass

from app.providers.base import ModelRequest, ModelResponse
from app.providers.gateway import ModelGateway, TokenBudget


@dataclass
class AgentContext:
    gateway: ModelGateway
    budget: TokenBudget
    org_policy: str | None = None

    def call(self, request: ModelRequest) -> ModelResponse:
        return self.gateway.complete(request, self.budget)


def issue_blocks(title: str, body: str, issue_ref: str) -> str:
    from app.core.prompting import untrusted_block

    return untrusted_block(f"Title: {title}\n\n{body or '(no description)'}", source="github_issue", ref=issue_ref)


def files_block(files: list[dict], source: str = "repository_file") -> str:
    from app.core.prompting import untrusted_block

    return "\n".join(
        untrusted_block(f.get("snippet") or f.get("content") or "", source=source, ref=f["path"]) for f in files
    )
