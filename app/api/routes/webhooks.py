from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.dependencies import get_db, get_settings_dep
from app.config import Settings
from app.core.logging import bind_context, get_logger, log_event, reset_context
from app.core.security import verify_github_signature
from app.services.webhook_intake import process

router = APIRouter()
log = get_logger("devpilot.webhooks")


@router.post("/webhooks/github")
async def github_webhook(
    request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings_dep)
):
    client = request.client.host if request.client else "unknown"
    if not request.app.state.webhook_limiter.allow(f"ip:{client}"):
        return JSONResponse({"status": "rejected", "reason": "rate limited"}, status_code=429)

    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.max_webhook_body_bytes:
        return JSONResponse({"status": "rejected", "reason": "payload too large"}, status_code=413)
    body = await request.body()  # exact raw bytes - required for HMAC
    if len(body) > settings.max_webhook_body_bytes:
        return JSONResponse({"status": "rejected", "reason": "payload too large"}, status_code=413)

    if not verify_github_signature(
        settings.github_webhook_secret.get_secret_value(), body, request.headers.get("x-hub-signature-256")
    ):
        log_event(log, "webhook signature rejected", client=client)
        return JSONResponse({"status": "rejected", "reason": "invalid signature"}, status_code=401)

    event_type = request.headers.get("x-github-event", "")
    delivery_id = request.headers.get("x-github-delivery", "")
    if not event_type or not delivery_id or len(delivery_id) > 100:
        return JSONResponse({"status": "rejected", "reason": "missing event headers"}, status_code=400)
    try:
        payload = json.loads(body)
    except ValueError:
        return JSONResponse({"status": "rejected", "reason": "malformed JSON"}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"status": "rejected", "reason": "payload must be an object"}, status_code=400)

    token = bind_context(correlation_id=delivery_id or str(uuid.uuid4()))
    try:
        result = process(db, settings, event_type=event_type, delivery_id=delivery_id, payload=payload)
        log_event(log, "webhook processed", event=event_type, status=result.status, reason=result.reason)
    finally:
        reset_context(token)
    # 202 for accepted work; 200 for everything else that was *validly* received.
    code = 202 if result.status == "accepted" else 200
    return JSONResponse(
        {"status": result.status, "reason": result.reason, "task_id": str(result.task_id) if result.task_id else None},
        status_code=code,
    )
