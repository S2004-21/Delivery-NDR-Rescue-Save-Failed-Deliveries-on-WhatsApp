"""Idempotent outbox writer with lost-response reconciliation."""

import hashlib
import json
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Conversation, Event, Outbox, OutboxStatus, utcnow
from app.tms.client import TMSClient, TMSError

logger = logging.getLogger(__name__)


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def make_idempotency_key(
    tenant: str,
    ndr_id: str,
    action: str,
    payload: dict[str, Any],
) -> str:
    material = f"{tenant}|{ndr_id}|{action}|{canonical_json(payload)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _timeline_matches_action(shipment: dict[str, Any], action: str, payload: dict[str, Any]) -> bool:
    """Best-effort check whether a write landed on GET /v1/shipments/{awb}."""
    if not isinstance(shipment, dict):
        return False
    status = str(shipment.get("status") or "").lower()
    payment_mode = str(shipment.get("payment_mode") or "").lower()
    timeline = shipment.get("timeline") or shipment.get("events") or []
    if not isinstance(timeline, list):
        timeline = []

    norm_action = action.replace("_", "-")
    if norm_action == "prepaid" and payment_mode == "prepaid":
        return True
    if norm_action == "rto" and "rto" in status:
        return True
    if norm_action == "opt-out" and ("opt_out" in status or "opt-out" in status or shipment.get("opted_out") is True):
        return True

    target_date = str(payload.get("date") or "")
    target_slot = str(payload.get("slot") or "").lower()
    target_pin = str(payload.get("pincode") or "")

    for entry in reversed(timeline):
        if not isinstance(entry, dict):
            continue
        blob = canonical_json(entry).lower()
        if norm_action == "reattempt":
            if ("reattempt" in blob or "reschedul" in blob) and (
                not target_date or target_date in blob
            ):
                if not target_slot or target_slot in blob:
                    return True
        elif norm_action == "address":
            if "address" in blob and (not target_pin or target_pin in blob):
                return True
        elif norm_action == "prepaid":
            if "prepaid" in blob or "payment" in blob:
                return True
        elif norm_action == "rto":
            if "rto" in blob:
                return True
        elif norm_action == "opt-out":
            if "opt-out" in blob or "opt_out" in blob or "optout" in blob:
                return True
    return False


async def execute_outbox_write(
    db: Session,
    tms: TMSClient,
    *,
    api_key: str,
    conversation: Conversation,
    tenant: str,
    ndr_id: str,
    awb: str,
    action: str,
    payload: dict[str, Any],
) -> Outbox:
    """Persist an outbox row and execute the TMS write idempotently.

    Never reports confirmed without either a 2xx response or positive verification via
    GET /v1/shipments/{awb}. Ambiguous outcomes are marked ``unknown``.
    """
    idem_key = make_idempotency_key(tenant, ndr_id, action, payload)
    existing = db.scalar(select(Outbox).where(Outbox.idempotency_key == idem_key))

    if existing is not None:
        if existing.status == OutboxStatus.CONFIRMED:
            db.add(
                Event(
                    conversation_id=conversation.id,
                    awb=awb,
                    event_type="write_deduplicated",
                    payload={"action": action, "idempotency_key": idem_key, "status": existing.status},
                )
            )
            db.commit()
            return existing
        row = existing
    else:
        row = Outbox(
            idempotency_key=idem_key,
            conversation_id=conversation.id,
            ndr_id=ndr_id,
            awb=awb,
            action=action,
            payload=payload,
            status=OutboxStatus.IN_FLIGHT,
            attempts=0,
        )
        db.add(row)
        db.add(
            Event(
                conversation_id=conversation.id,
                awb=awb,
                event_type="write_attempted",
                payload={"action": action, "idempotency_key": idem_key, "payload": payload},
            )
        )
        db.commit()
        db.refresh(row)

    row.status = OutboxStatus.IN_FLIGHT
    row.attempts += 1
    row.updated_at = utcnow()
    db.commit()

    try:
        http_status, body = await tms.post_action(
            api_key,
            awb,
            action,
            payload,
            idempotency_key=idem_key,
        )
        row.status = OutboxStatus.CONFIRMED
        row.http_status = http_status
        row.response_body = body if isinstance(body, dict) else {"data": body}
        row.error_message = None
        row.updated_at = utcnow()
        db.add(
            Event(
                conversation_id=conversation.id,
                awb=awb,
                event_type="write_result",
                payload={
                    "action": action,
                    "status": OutboxStatus.CONFIRMED,
                    "http_status": http_status,
                    "idempotency_key": idem_key,
                },
            )
        )
        db.commit()
        db.refresh(row)
        return row
    except TMSError as exc:
        row.http_status = exc.status_code
        row.error_message = str(exc)[:500]
        if not exc.retryable:
            row.status = OutboxStatus.FAILED
            row.response_body = exc.response_body if isinstance(exc.response_body, dict) else None
            row.updated_at = utcnow()
            db.add(
                Event(
                    conversation_id=conversation.id,
                    awb=awb,
                    event_type="write_result",
                    payload={
                        "action": action,
                        "status": OutboxStatus.FAILED,
                        "http_status": exc.status_code,
                        "idempotency_key": idem_key,
                        "error": str(exc)[:200],
                    },
                )
            )
            db.commit()
            db.refresh(row)
            return row

        # Response lost or 5xx/429 exhausted: verify shipment state before deciding!
        logger.warning(
            "Outbox write %s for %s exhausted retries; reconciling via GET /v1/shipments",
            action,
            awb,
        )
        try:
            shipment = await tms.get_shipment(api_key, awb, priority="high")
            if _timeline_matches_action(shipment, action, payload):
                row.status = OutboxStatus.CONFIRMED
                row.response_body = {"reconciled": True, "status": shipment.get("status")}
                row.error_message = None
            else:
                row.status = OutboxStatus.UNKNOWN
                row.response_body = {"reconciled": False, "status": shipment.get("status")}
        except TMSError as verify_exc:
            row.status = OutboxStatus.UNKNOWN
            row.error_message = f"{str(exc)[:250]} | verify failed: {str(verify_exc)[:200]}"

        row.updated_at = utcnow()
        db.add(
            Event(
                conversation_id=conversation.id,
                awb=awb,
                event_type="write_result",
                payload={
                    "action": action,
                    "status": row.status,
                    "reconciled": row.status == OutboxStatus.CONFIRMED,
                    "idempotency_key": idem_key,
                    "error": row.error_message,
                },
            )
        )
        db.commit()
        db.refresh(row)
        return row
