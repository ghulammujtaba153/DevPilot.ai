"""Structured JSON logging with correlation context and redaction (NFR-11)."""

from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import UTC, datetime

from app.core.redaction import redact, redact_obj

_CONTEXT_KEYS = ("correlation_id", "organization_id", "repository_id", "task_id", "agent_run_id")
_ctx: contextvars.ContextVar[dict | None] = contextvars.ContextVar("devpilot_log_ctx", default=None)


def bind_context(**kwargs) -> contextvars.Token:
    current = dict(_ctx.get() or {})
    current.update({k: str(v) for k, v in kwargs.items() if v is not None})
    return _ctx.set(current)


def reset_context(token: contextvars.Token) -> None:
    _ctx.reset(token)


def get_context() -> dict:
    return dict(_ctx.get() or {})


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        payload.update(_ctx.get() or {})
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update(redact_obj(extra))
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.handlers = [handler]
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_event(logger: logging.Logger, msg: str, level: int = logging.INFO, **fields) -> None:
    logger.log(level, msg, extra={"fields": fields})
