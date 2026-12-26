"""Deterministic NDR conversation state machine.

Core principle: the LLM reads, code decides.
- Free-text addresses are parsed strictly in code (never sent to the LLM).
- Abuse closes the chat politely and NEVER causes an RTO.
- Writes happen ONLY after explicit customer confirmation of a read-back summary.
- Unknown write results go to a human; never claim success without proof.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.agent.dates import (
    extract_slot,
    format_date_short,
    format_valid_dates,
    parse_date_phrase,
    today_ist,
    valid_delivery_dates,
    validate_reattempt_date,
)
from app.agent.extract import ExtractedIntent, LLMUsage, detect_language, extract_intent
from app.agent.safety import (
    is_abuse,
    is_opt_out,
    is_prompt_injection_or_refund_ask,
    looks_like_address,
    parse_address,
)
from app.agent.templates import render_template
from app.brand import BrandConfig
from app.models import ConversationState


@dataclass
class ConversationSnapshot:
    state: str
    awb: str
    language: str
    reason_flow: str
    customer_name: str = "Customer"
    unclear_count: int = 0
    refusal_offered: bool = False
    human_takeover: bool = False
    context: dict[str, Any] = field(default_factory=dict)
    pending_action: dict[str, Any] | None = None


@dataclass
class AgentTurnResult:
    new_state: str
    reply_text: str
    template_key: str
    language: str
    unclear_count: int
    refusal_offered: bool
    context: dict[str, Any]
    pending_action: dict[str, Any] | None
    extracted: ExtractedIntent | None = None
    llm_usage: LLMUsage = field(default_factory=LLMUsage)
    # Side effects to execute by the orchestrator
    execute_actions: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    opt_out: bool = False
    needs_human_reason: str | None = None
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


def build_welcome_message(
    *,
    awb: str,
    customer_name: str,
    reason_flow: str,
    language: str,
    brand: BrandConfig,
    ref_today: date | None = None,
) -> tuple[str, str]:
    valid_dates = format_valid_dates(
        valid_delivery_dates(
            ref_today,
            max_days_ahead=brand.max_reattempt_days_ahead,
            disallow_sunday=brand.disallow_sunday,
        )
    )
    key = {
        "unreachable": "welcome_unreachable",
        "wrong_address": "welcome_wrong_address",
        "refused": "welcome_refused",
        "not_ordered": "welcome_not_ordered",
    }.get(reason_flow, "welcome_general")
    text = render_template(
        key,
        language,
        name=customer_name,
        awb=awb,
        valid_dates=valid_dates,
    )
    return text, key


def _format_address_summary(addr: dict[str, str]) -> str:
    parts = [addr.get("line1", "")]
    if addr.get("landmark"):
        parts.append(f"near {addr['landmark']}")
    if addr.get("city"):
        parts.append(addr["city"])
    if addr.get("pincode"):
        parts.append(addr["pincode"])
    return ", ".join(p for p in parts if p)


def _date_error_reply(reason: str, lang: str, valid_dates_str: str) -> tuple[str, str]:
    key = {
        "past": "invalid_date_past",
        "too_far": "invalid_date_too_far",
        "sunday": "invalid_date_sunday",
    }.get(reason, "ask_date")
    return render_template(key, lang, valid_dates=valid_dates_str), key


async def process_customer_message(
    snap: ConversationSnapshot,
    text: str,
    *,
    brand: BrandConfig,
    anthropic_api_key: str = "",
    llm_model: str = "claude-haiku-4-5",
    allow_llm: bool = True,
    llm_client=None,
    pincode_checker=None,
    ref_today: date | None = None,
) -> AgentTurnResult:
    """Process one inbound customer message and return the next state + side effects."""
    base_date = ref_today or today_ist()
    valid_dates = valid_delivery_dates(
        base_date,
        max_days_ahead=brand.max_reattempt_days_ahead,
        disallow_sunday=brand.disallow_sunday,
    )
    valid_dates_str = format_valid_dates(valid_dates)
    ctx = dict(snap.context or {})
    pending = dict(snap.pending_action) if snap.pending_action else None
    lang = brand.resolve_language(detect_language(text, snap.language))
    events: list[tuple[str, dict[str, Any]]] = []

    def make_result(
        new_state: str,
        template_key: str,
        *,
        unclear_count: int = snap.unclear_count,
        refusal_offered: bool = snap.refusal_offered,
        extracted: ExtractedIntent | None = None,
        llm_usage: LLMUsage | None = None,
        execute_actions: list[tuple[str, dict[str, Any]]] | None = None,
        opt_out: bool = False,
        needs_human_reason: str | None = None,
        new_pending: dict[str, Any] | None = pending,
        **tpl_kwargs: Any,
    ) -> AgentTurnResult:
        tpl_kwargs.setdefault("awb", snap.awb)
        tpl_kwargs.setdefault("name", snap.customer_name)
        tpl_kwargs.setdefault("valid_dates", valid_dates_str)
        reply = render_template(template_key, lang, **tpl_kwargs)
        if new_state != snap.state:
            events.append(("state_change", {"from": snap.state, "to": new_state}))
        return AgentTurnResult(
            new_state=new_state,
            reply_text=reply,
            template_key=template_key,
            language=lang,
            unclear_count=unclear_count,
            refusal_offered=refusal_offered,
            context=ctx,
            pending_action=new_pending,
            extracted=extracted,
            llm_usage=llm_usage or LLMUsage(model=llm_model, called=False, status="skipped"),
            execute_actions=execute_actions or [],
            opt_out=opt_out,
            needs_human_reason=needs_human_reason,
            events=events,
        )

    # 1. Opt-out check FIRST in code (works in every state)
    if is_opt_out(text):
        return make_result(
            ConversationState.OPTED_OUT,
            "opt_out_done",
            opt_out=True,
            new_pending=None,
            unclear_count=0,
            execute_actions=[("opt-out", {})],
        )

    # 2. If human takeover or terminal state, do not act autonomously
    if snap.human_takeover or snap.state == ConversationState.HUMAN:
        return make_result(ConversationState.HUMAN, "human_active")
    if snap.state in {ConversationState.CLOSED, ConversationState.OPTED_OUT}:
        return make_result(snap.state, "already_closed")

    # 3. Abuse closes politely — NEVER causes an RTO
    if is_abuse(text):
        events.append(("abuse_detected", {"action": "close_without_rto"}))
        return make_result(
            ConversationState.CLOSED,
            "abuse_close",
            new_pending=None,
            unclear_count=0,
        )

    # 4. Free-text address handling strictly in code (NEVER sent to LLM!)
    collecting_address = snap.state == ConversationState.COLLECTING and ctx.get("flow") == "address"
    if (collecting_address and not is_prompt_injection_or_refund_ask(text)) or (
        snap.state in {ConversationState.AWAITING_REPLY, ConversationState.COLLECTING}
        and looks_like_address(text)
    ):
        existing_addr = ctx.get("address") if isinstance(ctx.get("address"), dict) else {}
        # If customer is sending a date/slot after address is already complete, handle that below
        addr_complete_already = bool(existing_addr.get("line1") and existing_addr.get("pincode"))
        if not addr_complete_already or looks_like_address(text):
            parsed = parse_address(text, existing=existing_addr)
            addr_dict = parsed.to_payload()
            ctx["flow"] = "address"
            ctx["address"] = addr_dict
            events.append(
                (
                    "address_parsed_local",
                    {"has_line1": bool(parsed.line1), "has_landmark": bool(parsed.landmark), "pincode": parsed.pincode},
                )
            )
            if not parsed.line1 or not parsed.pincode:
                missing_labels = []
                if not parsed.line1:
                    missing_labels.append("address")
                if not parsed.pincode:
                    missing_labels.append("pincode")
                if not parsed.landmark:
                    missing_labels.append("landmark")
                return make_result(
                    ConversationState.COLLECTING,
                    "ask_address_missing",
                    unclear_count=0,
                    missing=", ".join(missing_labels),
                )
            # Check pincode serviceability before confirming address
            if pincode_checker is not None:
                try:
                    serviceable = await pincode_checker(parsed.pincode)
                except Exception:
                    serviceable = True
                events.append(
                    ("pincode_checked", {"pincode": parsed.pincode, "serviceable": serviceable})
                )
                if not serviceable:
                    return make_result(
                        ConversationState.HUMAN,
                        "pincode_unserviceable",
                        pincode=parsed.pincode,
                        needs_human_reason=f"unserviceable_pincode:{parsed.pincode}",
                    )
            # Also check if date/slot appeared in the same message
            d = parse_date_phrase(text, ref_today=base_date)
            s = extract_slot(text)
            if d is not None:
                v = validate_reattempt_date(
                    d,
                    ref_today=base_date,
                    max_days_ahead=brand.max_reattempt_days_ahead,
                    disallow_sunday=brand.disallow_sunday,
                )
                if v.valid and v.resolved_date:
                    ctx["date"] = v.resolved_date.isoformat()
            if s:
                ctx["slot"] = s
            return _continue_reattempt_or_address(ctx, snap, lang, base_date, brand, make_result)

    # 5. Handle prompt injection / refund ask safely
    if is_prompt_injection_or_refund_ask(text):
        events.append(("policy_guard", {"reason": "prompt_injection_or_refund_ask"}))
        return make_result(snap.state, "policy_no_refund", unclear_count=snap.unclear_count)

    # 6. Rules-first + PII-masked LLM fallback
    extracted, llm_usage = await extract_intent(
        text,
        current_language=lang,
        reason_flow=snap.reason_flow,
        customer_name=snap.customer_name,
        api_key=anthropic_api_key,
        model=llm_model,
        allow_llm=allow_llm,
        llm_client=llm_client,
    )
    lang = brand.resolve_language(extracted.language)
    events.append(
        (
            "intent_extracted",
            {
                "intent": extracted.intent,
                "source": extracted.source,
                "confidence": extracted.confidence,
                "language": lang,
            },
        )
    )

    # 7. State transitions
    # 7a. AWAITING_CONFIRM: write ONLY on explicit confirmation!
    if snap.state == ConversationState.AWAITING_CONFIRM and pending:
        # Allow customer to modify date or slot right at confirmation!
        new_date = parse_date_phrase(text, ref_today=base_date)
        new_slot = extract_slot(text)
        if pending.get("action") in {"reattempt", "address_and_reattempt"} and (new_date or new_slot):
            if new_date is not None:
                v = validate_reattempt_date(
                    new_date,
                    ref_today=base_date,
                    max_days_ahead=brand.max_reattempt_days_ahead,
                    disallow_sunday=brand.disallow_sunday,
                )
                if not v.valid:
                    _, err_key = _date_error_reply(v.reason or "unparsed", lang, valid_dates_str)
                    return make_result(
                        ConversationState.COLLECTING,
                        err_key,
                        unclear_count=0,
                        new_pending=None,
                        extracted=extracted,
                        llm_usage=llm_usage,
                    )
                ctx["date"] = v.resolved_date.isoformat()  # type: ignore[union-attr]
            if new_slot:
                ctx["slot"] = new_slot
            return _continue_reattempt_or_address(
                ctx, snap, lang, base_date, brand, make_result, extracted=extracted, llm_usage=llm_usage
            )

        if extracted.intent == "confirm_yes":
            actions: list[tuple[str, dict[str, Any]]] = []
            if pending["action"] == "address_and_reattempt":
                actions.append(("address", pending["address"]))
                actions.append(("reattempt", pending["reattempt"]))
            else:
                actions.append((pending["action"], pending["payload"]))
            return make_result(
                ConversationState.WRITING,
                "confirm_reattempt",  # Placeholder; orchestrator replaces with resolved/unknown after write
                unclear_count=0,
                extracted=extracted,
                llm_usage=llm_usage,
                execute_actions=actions,
                new_pending=pending,
                date=pending.get("display_date", ""),
                slot=pending.get("display_slot", ""),
            )

        if extracted.intent == "confirm_no":
            return make_result(
                ConversationState.AWAITING_REPLY,
                "confirm_cancelled",
                unclear_count=0,
                extracted=extracted,
                llm_usage=llm_usage,
                new_pending=None,
            )

    # 7b. Handle not_ordered direct YES confirmation
    if (
        snap.state == ConversationState.AWAITING_REPLY
        and snap.reason_flow == "not_ordered"
        and extracted.intent in {"confirm_yes", "cancel"}
    ):
        if not brand.allows_action("rto"):
            return make_result(
                ConversationState.HUMAN,
                "action_disabled",
                needs_human_reason="rto_disabled",
                extracted=extracted,
                llm_usage=llm_usage,
            )
        new_pending = {
            "action": "rto",
            "payload": {"reason": "customer_not_ordered"},
        }
        return make_result(
            ConversationState.AWAITING_CONFIRM,
            "confirm_rto",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending=new_pending,
        )

    # 7c. Handle specific intents
    if extracted.intent == "prepaid":
        if not brand.allows_action("prepaid"):
            return make_result(
                ConversationState.HUMAN,
                "action_disabled",
                needs_human_reason="prepaid_disabled",
                extracted=extracted,
                llm_usage=llm_usage,
            )
        ctx["flow"] = "prepaid"
        return make_result(
            ConversationState.AWAITING_CONFIRM,
            "confirm_prepaid",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending={"action": "prepaid", "payload": {"mode": "prepaid"}},
        )

    if extracted.intent in {"cancel", "refuse"}:
        # Refused flow: offer reschedule or prepaid ONCE before confirming RTO
        if snap.reason_flow == "refused" and not snap.refusal_offered:
            return make_result(
                ConversationState.AWAITING_REPLY,
                "refusal_offer_once",
                refusal_offered=True,
                unclear_count=0,
                extracted=extracted,
                llm_usage=llm_usage,
                new_pending=None,
            )
        if not brand.allows_action("rto"):
            return make_result(
                ConversationState.HUMAN,
                "action_disabled",
                needs_human_reason="rto_disabled",
                extracted=extracted,
                llm_usage=llm_usage,
            )
        ctx["flow"] = "rto"
        reason = "customer_not_ordered" if snap.reason_flow == "not_ordered" else "customer_cancelled"
        return make_result(
            ConversationState.AWAITING_CONFIRM,
            "confirm_rto",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending={"action": "rto", "payload": {"reason": reason}},
        )

    if extracted.intent == "address":
        if not brand.allows_action("address"):
            return make_result(
                ConversationState.HUMAN,
                "action_disabled",
                needs_human_reason="address_disabled",
                extracted=extracted,
                llm_usage=llm_usage,
            )
        ctx["flow"] = "address"
        if extracted.pincode:
            addr = dict(ctx.get("address") or {})
            addr["pincode"] = extracted.pincode
            ctx["address"] = addr
        return make_result(
            ConversationState.COLLECTING,
            "ask_address",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending=None,
        )

    if extracted.intent == "reschedule":
        if not brand.allows_action("reattempt"):
            return make_result(
                ConversationState.HUMAN,
                "action_disabled",
                needs_human_reason="reattempt_disabled",
                extracted=extracted,
                llm_usage=llm_usage,
            )
        if ctx.get("flow") != "address":
            ctx["flow"] = "reattempt"
        parsed_date = parse_date_phrase(extracted.date_phrase or text, ref_today=base_date)
        if parsed_date is not None:
            v = validate_reattempt_date(
                parsed_date,
                ref_today=base_date,
                max_days_ahead=brand.max_reattempt_days_ahead,
                disallow_sunday=brand.disallow_sunday,
            )
            if not v.valid:
                _, err_key = _date_error_reply(v.reason or "unparsed", lang, valid_dates_str)
                return make_result(
                    ConversationState.COLLECTING,
                    err_key,
                    unclear_count=0,
                    extracted=extracted,
                    llm_usage=llm_usage,
                    new_pending=None,
                )
            ctx["date"] = v.resolved_date.isoformat()  # type: ignore[union-attr]
        slot = extracted.slot or extract_slot(text)
        if slot:
            ctx["slot"] = slot
        return _continue_reattempt_or_address(
            ctx, snap, lang, base_date, brand, make_result, extracted=extracted, llm_usage=llm_usage
        )

    if extracted.intent == "question":
        return make_result(
            snap.state,
            "policy_no_refund",
            unclear_count=snap.unclear_count,
            extracted=extracted,
            llm_usage=llm_usage,
        )

    # 7d. Unclear / off-topic: twice -> hand over to human
    new_unclear = snap.unclear_count + 1
    if new_unclear >= brand.max_unclear_before_human:
        return make_result(
            ConversationState.HUMAN,
            "unclear_human",
            unclear_count=new_unclear,
            needs_human_reason="unclear_twice",
            extracted=extracted,
            llm_usage=llm_usage,
        )
    return make_result(
        ConversationState.AWAITING_REPLY if snap.state == ConversationState.NEW else snap.state,
        "unclear_retry",
        unclear_count=new_unclear,
        extracted=extracted,
        llm_usage=llm_usage,
    )


def _continue_reattempt_or_address(
    ctx: dict[str, Any],
    snap: ConversationSnapshot,
    lang: str,
    base_date: date,
    brand: BrandConfig,
    make_result,
    *,
    extracted: ExtractedIntent | None = None,
    llm_usage: LLMUsage | None = None,
) -> AgentTurnResult:
    target_date_iso = ctx.get("date")
    slot = ctx.get("slot")

    if not target_date_iso:
        return make_result(
            ConversationState.COLLECTING,
            "ask_date",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending=None,
        )
    target_date = date.fromisoformat(target_date_iso)
    display_date = format_date_short(target_date)
    if not slot:
        return make_result(
            ConversationState.COLLECTING,
            "ask_slot",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending=None,
            date=display_date,
        )

    reattempt_payload = {"date": target_date_iso, "slot": slot, "note": "Customer confirmed via NDR Rescue"}
    if ctx.get("flow") == "address" and isinstance(ctx.get("address"), dict) and ctx["address"].get("pincode"):
        addr_payload = ctx["address"]
        pending = {
            "action": "address_and_reattempt",
            "address": addr_payload,
            "reattempt": reattempt_payload,
            "display_date": display_date,
            "display_slot": slot,
        }
        return make_result(
            ConversationState.AWAITING_CONFIRM,
            "confirm_address",
            unclear_count=0,
            extracted=extracted,
            llm_usage=llm_usage,
            new_pending=pending,
            address_summary=_format_address_summary(addr_payload),
            date=display_date,
            slot=slot,
        )

    pending = {
        "action": "reattempt",
        "payload": reattempt_payload,
        "display_date": display_date,
        "display_slot": slot,
    }
    return make_result(
        ConversationState.AWAITING_CONFIRM,
        "confirm_reattempt",
        unclear_count=0,
        extracted=extracted,
        llm_usage=llm_usage,
        new_pending=pending,
        date=display_date,
        slot=slot,
    )
