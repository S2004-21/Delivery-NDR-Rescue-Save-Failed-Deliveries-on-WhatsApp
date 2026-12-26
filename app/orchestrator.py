"""Conversation orchestrator tying DB locking, state machine, TMS outbox, and reminders together."""

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.machine import (
    ConversationSnapshot,
    build_welcome_message,
    process_customer_message,
)
from app.agent.templates import render_template
from app.brand import BrandConfig
from app.config import Settings
from app.crypto import decrypt_secret
from app.jobs.reminders import ReminderScheduler
from app.models import (
    Conversation,
    ConversationState,
    Event,
    LLMUsageLog,
    Message,
    OptOut,
    OutboxStatus,
    Shipment,
    utcnow,
)
from app.tms.client import TMSClient, TMSError
from app.tms.outbox import execute_outbox_write

logger = logging.getLogger(__name__)


def _resolve_api_key(conv: Conversation, settings: Settings) -> str:
    if conv.encrypted_tms_api_key:
        try:
            key = decrypt_secret(conv.encrypted_tms_api_key, settings.app_secret, aad=conv.id)
            if key:
                return key
        except ValueError:
            logger.error("Failed to decrypt conversation TMS key for %s", conv.id)
    return settings.tms_api_key


def _llm_budget_remaining(db: Session, settings: Settings) -> bool:
    if not settings.anthropic_api_key:
        return False
    today_utc = utcnow().strftime("%Y-%m-%d")
    used = db.scalar(
        select(func.count(LLMUsageLog.id)).where(LLMUsageLog.day_utc == today_utc)
    ) or 0
    return used < settings.max_llm_calls_per_day


def ensure_welcome_message(
    db: Session,
    conv: Conversation,
    shipment: Shipment,
    *,
    brand: BrandConfig,
    settings: Settings,
    scheduler: ReminderScheduler | None = None,
) -> Message | None:
    """Send the initial outbound message if conversation is NEW (and not opted out)."""
    if conv.state != ConversationState.NEW:
        return None
    if shipment.customer_phone_hash:
        suppressed = db.scalar(
            select(OptOut).where(OptOut.phone_hash == shipment.customer_phone_hash)
        )
        if suppressed is not None:
            conv.state = ConversationState.OPTED_OUT
            conv.reminder_due_at = None
            db.add(
                Event(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    event_type="opt_out_suppressed",
                    payload={"reason": "existing_opt_out"},
                )
            )
            db.commit()
            return None

    text, tpl_key = build_welcome_message(
        awb=conv.awb,
        customer_name=shipment.customer_name,
        reason_flow=conv.reason_flow,
        language=conv.language,
        brand=brand,
    )
    now = utcnow()
    msg = Message(
        conversation_id=conv.id,
        direction="outbound",
        sender="agent",
        body=text,
        template_key=tpl_key,
        dedupe_key=f"welcome:{conv.id}",
    )
    conv.state = ConversationState.AWAITING_REPLY
    conv.first_outbound_at = now
    conv.reminder_due_at = now + timedelta(seconds=settings.reminder_after_seconds)
    conv.updated_at = now
    db.add(msg)
    db.add(
        Event(
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="message_sent",
            payload={"template_key": tpl_key, "direction": "outbound"},
        )
    )
    db.add(
        Event(
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="state_change",
            payload={"from": ConversationState.NEW, "to": ConversationState.AWAITING_REPLY},
        )
    )
    db.commit()
    db.refresh(msg)
    if scheduler is not None:
        scheduler.notify(conv.reminder_due_at)
    return msg


async def handle_inbound_message(
    db: Session,
    tms: TMSClient,
    conv_id: str,
    text: str,
    *,
    brand: BrandConfig,
    settings: Settings,
    dedupe_key: str | None = None,
    llm_client=None,
) -> dict[str, Any]:
    """Lock conversation, process one inbound message, execute TMS writes, and return result."""
    # Row lock on Postgres (no-op on SQLite)
    stmt = select(Conversation).where(Conversation.id == conv_id)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    conv = db.scalar(stmt)
    if conv is None:
        raise ValueError(f"Conversation {conv_id} not found")

    shipment = db.scalar(select(Shipment).where(Shipment.id == conv.shipment_id))
    if shipment is None:
        raise ValueError(f"Shipment {conv.shipment_id} not found")

    # Drop duplicate inbound messages via dedupe_key
    if dedupe_key:
        existing_msg = db.scalar(
            select(Message).where(
                Message.conversation_id == conv.id, Message.dedupe_key == dedupe_key
            )
        )
        if existing_msg is not None:
            return {
                "duplicate": True,
                "conversation_id": conv.id,
                "awb": conv.awb,
                "state": conv.state,
                "reply": None,
                "confirmed_outcome": conv.confirmed_outcome,
            }

    now = utcnow()
    inbound = Message(
        conversation_id=conv.id,
        direction="inbound",
        sender="customer",
        body=text,
        dedupe_key=dedupe_key,
    )
    db.add(inbound)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {
            "duplicate": True,
            "conversation_id": conv.id,
            "awb": conv.awb,
            "state": conv.state,
            "reply": None,
            "confirmed_outcome": conv.confirmed_outcome,
        }

    # Cancel any pending reminder on ANY customer reply
    if conv.first_customer_reply_at is None:
        conv.first_customer_reply_at = now
    conv.reminder_due_at = None
    conv.updated_at = now

    db.add(
        Event(
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="reply_received",
            payload={"length": len(text), "dedupe_key": dedupe_key},
        )
    )
    db.commit()

    # If a human agent has taken over, stay silent!
    if conv.human_takeover:
        return {
            "duplicate": False,
            "conversation_id": conv.id,
            "awb": conv.awb,
            "state": conv.state,
            "reply": None,
            "human_takeover": True,
            "confirmed_outcome": conv.confirmed_outcome,
        }

    api_key = _resolve_api_key(conv, settings)

    async def pincode_checker(pincode: str) -> bool:
        if not api_key:
            return True
        try:
            data = await tms.check_pincode(api_key, pincode, priority="high")
            if "serviceable" in data:
                return bool(data["serviceable"])
            if "is_serviceable" in data:
                return bool(data["is_serviceable"])
            return True
        except TMSError as exc:
            if exc.status_code == 404:
                return False
            return True

    allow_llm = llm_client is not None or _llm_budget_remaining(db, settings)
    snap = ConversationSnapshot(
        state=conv.state,
        awb=conv.awb,
        language=conv.language,
        reason_flow=conv.reason_flow,
        customer_name=shipment.customer_name,
        unclear_count=conv.unclear_count,
        refusal_offered=conv.refusal_offered,
        human_takeover=conv.human_takeover,
        context=dict(conv.context or {}),
        pending_action=dict(conv.pending_action) if conv.pending_action else None,
    )

    turn = await process_customer_message(
        snap,
        text,
        brand=brand,
        anthropic_api_key=settings.anthropic_api_key,
        llm_model=settings.llm_model,
        allow_llm=allow_llm,
        llm_client=llm_client,
        pincode_checker=pincode_checker,
    )

    # Record LLM usage if called
    if turn.llm_usage.called:
        db.add(
            LLMUsageLog(
                day_utc=utcnow().strftime("%Y-%m-%d"),
                conversation_id=conv.id,
                model=turn.llm_usage.model,
                input_tokens=turn.llm_usage.input_tokens,
                output_tokens=turn.llm_usage.output_tokens,
                status=turn.llm_usage.status,
            )
        )

    for ev_type, ev_payload in turn.events:
        db.add(
            Event(
                conversation_id=conv.id,
                awb=conv.awb,
                event_type=ev_type,
                payload=ev_payload,
            )
        )

    # Persist opt-out suppression (even if TMS write fails)
    if turn.opt_out:
        conv.reminder_due_at = None
        if shipment.customer_phone_hash:
            exists = db.scalar(
                select(OptOut).where(OptOut.phone_hash == shipment.customer_phone_hash)
            )
            if exists is None:
                db.add(
                    OptOut(
                        phone_hash=shipment.customer_phone_hash,
                        awb=conv.awb,
                        reason="customer_stop",
                    )
                )
        db.add(
            Event(
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="opt_out",
                payload={"awb": conv.awb},
            )
        )

    conv.language = turn.language
    conv.unclear_count = turn.unclear_count
    conv.refusal_offered = turn.refusal_offered
    conv.context = turn.context
    conv.pending_action = turn.pending_action
    conv.state = turn.new_state
    if turn.needs_human_reason:
        conv.needs_human_reason = turn.needs_human_reason
    conv.version += 1
    conv.updated_at = utcnow()
    db.commit()

    reply_text = turn.reply_text
    reply_template = turn.template_key
    write_results: list[dict[str, Any]] = []

    # Execute TMS writes synchronously before returning (eval hook requirement!)
    if turn.execute_actions:
        if not api_key and not turn.opt_out:
            # No API key configured -> escalate to human rather than faking success!
            conv.state = ConversationState.HUMAN
            conv.needs_human_reason = "missing_tms_api_key"
            reply_template = "write_unknown_human"
            reply_text = render_template("write_unknown_human", conv.language, awb=conv.awb)
            db.add(
                Event(
                    conversation_id=conv.id,
                    awb=conv.awb,
                    event_type="write_skipped_no_key",
                    payload={"actions": [a for a, _ in turn.execute_actions]},
                )
            )
            db.commit()
        elif api_key:
            all_confirmed = True
            for action, payload in turn.execute_actions:
                outbox_row = await execute_outbox_write(
                    db,
                    tms,
                    api_key=api_key,
                    conversation=conv,
                    tenant=shipment.tenant,
                    ndr_id=shipment.ndr_id,
                    awb=conv.awb,
                    action=action,
                    payload=payload,
                )
                write_results.append(
                    {
                        "action": action,
                        "status": outbox_row.status,
                        "idempotency_key": outbox_row.idempotency_key,
                        "http_status": outbox_row.http_status,
                    }
                )
                if outbox_row.status != OutboxStatus.CONFIRMED:
                    all_confirmed = False
                    break

            if not turn.opt_out:
                if all_confirmed:
                    pending_kind = (turn.pending_action or {}).get("action", "reattempt")
                    resolved_map = {
                        "reattempt": ("resolved_reattempt", "reattempt"),
                        "address_and_reattempt": ("resolved_address", "address"),
                        "prepaid": ("resolved_prepaid", "prepaid"),
                        "rto": ("resolved_rto", "rto"),
                    }
                    reply_template, outcome = resolved_map.get(
                        pending_kind, ("resolved_reattempt", pending_kind)
                    )
                    reply_text = render_template(
                        reply_template,
                        conv.language,
                        awb=conv.awb,
                        date=(turn.pending_action or {}).get("display_date", ""),
                        slot=(turn.pending_action or {}).get("display_slot", ""),
                    )
                    prev_state = conv.state
                    conv.state = ConversationState.RESOLVED
                    conv.confirmed_outcome = outcome
                    conv.resolved_at = utcnow()
                    conv.pending_action = None
                    shipment.status = "resolved"
                    db.add(
                        Event(
                            conversation_id=conv.id,
                            awb=conv.awb,
                            event_type="state_change",
                            payload={"from": prev_state, "to": ConversationState.RESOLVED, "outcome": outcome},
                        )
                    )
                else:
                    # NEVER report success when outbox status is failed or unknown!
                    prev_state = conv.state
                    conv.state = ConversationState.HUMAN
                    conv.needs_human_reason = "write_failed_or_unknown"
                    reply_template = "write_unknown_human"
                    reply_text = render_template("write_unknown_human", conv.language, awb=conv.awb)
                    db.add(
                        Event(
                            conversation_id=conv.id,
                            awb=conv.awb,
                            event_type="state_change",
                            payload={"from": prev_state, "to": ConversationState.HUMAN, "reason": "write_unknown"},
                        )
                    )
                conv.updated_at = utcnow()
                db.commit()

    # Save outbound reply message (unless a human took over mid-write!)
    db.refresh(conv)
    if not conv.human_takeover:
        out_msg = Message(
            conversation_id=conv.id,
            direction="outbound",
            sender="agent",
            body=reply_text,
            template_key=reply_template,
        )
        db.add(out_msg)
        db.add(
            Event(
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="message_sent",
                payload={"template_key": reply_template, "direction": "outbound"},
            )
        )
        db.commit()
    else:
        reply_text = None  # Agent stays silent after human takeover

    return {
        "duplicate": False,
        "conversation_id": conv.id,
        "awb": conv.awb,
        "state": conv.state,
        "language": conv.language,
        "reply": reply_text,
        "template_key": reply_template,
        "intent": turn.extracted.intent if turn.extracted else None,
        "confirmed_outcome": conv.confirmed_outcome,
        "writes": write_results,
        "human_takeover": conv.human_takeover,
    }
