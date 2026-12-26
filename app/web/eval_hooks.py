"""Eval hooks and optional TMS webhook endpoint.

Eval hook paths (enabled ONLY when ENABLE_EVAL_HOOKS=true):
- POST /api/eval/conversations
- POST /api/eval/conversations/{conv_id}/messages
- GET  /api/eval/conversations/{conv_id}
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crypto import encrypt_secret, make_chat_token
from app.db import get_db
from app.models import Conversation, Event, Message, Outbox
from app.orchestrator import ensure_welcome_message, handle_inbound_message
from app.tms.client import TMSError
from app.tms.sync import upsert_ndr

logger = logging.getLogger(__name__)
router = APIRouter()


class CreateEvalConversationRequest(BaseModel):
    awb: str = Field(..., min_length=1, max_length=64)
    tms_api_key: str = Field(..., min_length=1, max_length=512)
    reason_code: str | None = None
    language: str | None = None
    customer_name: str | None = None


class EvalMessageRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    dedupe_key: str | None = Field(default=None, max_length=128)


def _require_eval_hooks(request: Request) -> None:
    if not request.app.state.settings.enable_eval_hooks:
        raise HTTPException(status_code=404, detail="Eval hooks are disabled")


@router.post("/api/eval/conversations")
async def create_eval_conversation(
    payload: CreateEvalConversationRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_eval_hooks(request)
    settings = request.app.state.settings
    tms = request.app.state.tms_client
    api_key = payload.tms_api_key.strip()
    awb = payload.awb.strip()

    # Use as few TMS requests as possible (1 lookup for NDR by AWB)
    record: dict[str, Any] | None = None
    try:
        items = await tms.list_ndrs(
            api_key, status="open", per_page=10, awb=awb, priority="high", max_pages=1
        )
        for item in items:
            if str(item.get("awb") or item.get("shipment_awb") or "") == awb:
                record = item
                break
        if record is None and items:
            record = items[0]
    except TMSError as exc:
        logger.warning("Eval NDR lookup failed for %s (status=%s)", awb, exc.status_code)

    if record is None:
        try:
            shipment_data = await tms.get_shipment(api_key, awb, priority="high")
            record = {
                "id": shipment_data.get("ndr_id") or shipment_data.get("id") or f"ndr-{awb}",
                "awb": shipment_data.get("awb") or awb,
                "status": shipment_data.get("status") or "open",
                "reason_code": payload.reason_code
                or shipment_data.get("reason_code")
                or shipment_data.get("ndr_reason")
                or "unreachable",
                "language": payload.language or shipment_data.get("language") or "en",
                "customer_name": payload.customer_name
                or shipment_data.get("customer_name")
                or "Customer",
                "customer_phone": shipment_data.get("customer_phone") or shipment_data.get("phone"),
            }
        except TMSError as exc:
            raise HTTPException(
                status_code=502 if exc.retryable else (exc.status_code or 400),
                detail="Failed to fetch shipment/NDR from TMS",
            ) from exc

    if payload.reason_code:
        record["reason_code"] = payload.reason_code
    if payload.language:
        record["language"] = payload.language
    if payload.customer_name:
        record["customer_name"] = payload.customer_name

    shipment, conv, _ = upsert_ndr(
        db, record, app_secret=settings.app_secret, tenant="eval", is_eval=True
    )
    # Encrypt and bind the supplied TMS API key to this conversation (never log it!)
    conv.encrypted_tms_api_key = encrypt_secret(api_key, settings.app_secret, aad=conv.id)
    conv.is_eval = True
    db.commit()
    db.refresh(conv)

    welcome = ensure_welcome_message(
        db,
        conv,
        shipment,
        brand=request.app.state.brand,
        settings=settings,
        scheduler=request.app.state.reminder_scheduler,
    )
    db.refresh(conv)

    token = make_chat_token(conv.id, settings.app_secret)
    return {
        "id": conv.id,
        "conversation_id": conv.id,
        "awb": conv.awb,
        "state": conv.state,
        "language": conv.language,
        "reason_flow": conv.reason_flow,
        "chat_url": f"/c/{token}",
        "welcome_message": welcome.body if welcome else None,
    }


@router.post("/api/eval/conversations/{conv_id}/messages")
async def post_eval_message(
    conv_id: str,
    payload: EvalMessageRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_eval_hooks(request)
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Responds ONLY after all TMS writes have finished
    result = await handle_inbound_message(
        db,
        request.app.state.tms_client,
        conv_id,
        payload.text,
        brand=request.app.state.brand,
        settings=request.app.state.settings,
        dedupe_key=payload.dedupe_key,
    )
    return result


@router.get("/api/eval/conversations/{conv_id}")
def get_eval_conversation(
    conv_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_eval_hooks(request)
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = list(
        db.scalars(
            select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at.asc())
        ).all()
    )
    events = list(
        db.scalars(
            select(Event).where(Event.conversation_id == conv.id).order_by(Event.created_at.asc())
        ).all()
    )
    outbox_rows = list(
        db.scalars(
            select(Outbox).where(Outbox.conversation_id == conv.id).order_by(Outbox.created_at.asc())
        ).all()
    )
    return {
        "conversation_id": conv.id,
        "awb": conv.awb,
        "state": conv.state,
        "language": conv.language,
        "confirmed_outcome": conv.confirmed_outcome,
        "human_takeover": conv.human_takeover,
        "needs_human_reason": conv.needs_human_reason,
        "messages": [
            {"direction": m.direction, "sender": m.sender, "body": m.body, "template_key": m.template_key}
            for m in messages
        ],
        "events": [
            {"event_type": e.event_type, "payload": e.payload}
            for e in events
        ],
        "outbox": [
            {
                "action": o.action,
                "status": o.status,
                "idempotency_key": o.idempotency_key,
                "http_status": o.http_status,
                "attempts": o.attempts,
            }
            for o in outbox_rows
        ],
    }


@router.post("/webhooks/tms")
async def tms_webhook(request: Request, db: Session = Depends(get_db)):
    """Optional webhook receiver for ndr.created events (polling remains primary)."""
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    event_type = str(body.get("event") or body.get("type") or "ndr.created")
    if event_type != "ndr.created":
        return {"status": "ignored", "event": event_type}

    data = body.get("data") if isinstance(body.get("data"), dict) else body
    if not data.get("awb") and not data.get("id") and not data.get("ndr_id"):
        raise HTTPException(status_code=400, detail="Webhook payload missing awb/id")

    shipment, conv, created = upsert_ndr(
        db,
        data,
        app_secret=request.app.state.settings.app_secret,
        tenant="webhook",
    )
    if created:
        ensure_welcome_message(
            db,
            conv,
            shipment,
            brand=request.app.state.brand,
            settings=request.app.state.settings,
            scheduler=request.app.state.reminder_scheduler,
        )
    return {"status": "ok", "conversation_id": conv.id, "awb": conv.awb, "created": created}
