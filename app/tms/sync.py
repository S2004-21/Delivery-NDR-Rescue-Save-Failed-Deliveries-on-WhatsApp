"""TMS polling and NDR upsert logic."""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crypto import hash_phone
from app.models import Conversation, ConversationState, Event, OptOut, Shipment, utcnow
from app.tms.client import TMSClient

logger = logging.getLogger(__name__)


def normalize_reason_flow(reason_code: str | None) -> str:
    code = (reason_code or "").strip().lower().replace("-", "_").replace(" ", "_")
    if code in {
        "unreachable",
        "customer_unavailable",
        "unavailable",
        "no_answer",
        "phone_switched_off",
        "switched_off",
        "door_locked",
        "premises_closed",
        "not_available",
        "customer_not_available",
    }:
        return "unreachable"
    if code in {
        "wrong_address",
        "incomplete_address",
        "address_issue",
        "address_not_found",
        "incorrect_address",
        "bad_address",
        "landmark_missing",
    }:
        return "wrong_address"
    if code in {
        "refused",
        "customer_refused",
        "cod_refused",
        "cash_not_ready",
        "delivery_refused",
        "no_cash",
        "order_refused",
    }:
        return "refused"
    if code in {
        "not_ordered",
        "did_not_order",
        "fake_order",
        "unrecognized_order",
        "cancelled_by_customer",
        "cancel_requested",
        "not_placed",
    }:
        return "not_ordered"
    if "address" in code:
        return "wrong_address"
    if "refus" in code or "cash" in code or "cod" in code:
        return "refused"
    if "not_order" in code or "did_not" in code or "fake" in code:
        return "not_ordered"
    if "unreach" in code or "unavail" in code or "door" in code or "no_answer" in code:
        return "unreachable"
    return "general"


def normalize_language(lang: str | None) -> str:
    value = (lang or "en").strip().lower()
    if value in {"en", "english", "eng"}:
        return "en"
    if value in {"hi", "hindi", "hin"}:
        return "hi"
    if value in {"hinglish", "hi-en", "hi_en"}:
        return "hinglish"
    if value in {"ta", "tamil", "tam"}:
        return "ta"
    return "en"


def extract_ndr_fields(record: dict[str, Any]) -> dict[str, Any]:
    ndr_id = str(
        record.get("id")
        or record.get("ndr_id")
        or record.get("awb")
        or ""
    )
    awb = str(record.get("awb") or record.get("shipment_awb") or ndr_id)
    reason_code = str(
        record.get("reason_code")
        or record.get("reason")
        or record.get("failure_reason")
        or "unknown"
    )
    language = normalize_language(record.get("language") or record.get("preferred_language"))
    customer_name = str(
        record.get("customer_name")
        or (record.get("customer") or {}).get("name")
        or "Customer"
    )
    phone = (
        record.get("customer_phone")
        or record.get("phone")
        or (record.get("customer") or {}).get("phone")
    )
    city = record.get("city") or (record.get("address") or {}).get("city")
    pincode = record.get("pincode") or (record.get("address") or {}).get("pincode")
    cod_amount = record.get("cod_amount") or record.get("amount")
    try:
        cod_amount_int = int(float(cod_amount)) if cod_amount is not None else None
    except (TypeError, ValueError):
        cod_amount_int = None

    return {
        "ndr_id": ndr_id,
        "awb": awb,
        "status": str(record.get("status") or "open"),
        "reason_code": reason_code,
        "language": language,
        "customer_name": customer_name,
        "phone": str(phone) if phone else None,
        "city": str(city) if city else None,
        "pincode": str(pincode) if pincode else None,
        "cod_amount": cod_amount_int,
    }


def upsert_ndr(
    db: Session,
    record: dict[str, Any],
    *,
    app_secret: str,
    tenant: str = "default",
    is_eval: bool = False,
) -> tuple[Shipment, Conversation, bool]:
    """Upsert shipment by ndr_id and ensure a conversation exists.

    Returns ``(shipment, conversation, created_new_conversation)``.
    """
    fields = extract_ndr_fields(record)
    if not fields["ndr_id"] or not fields["awb"]:
        raise ValueError("NDR record missing id/awb")

    phone_hash = hash_phone(fields["phone"], app_secret) if fields["phone"] else None
    shipment = db.scalar(select(Shipment).where(Shipment.ndr_id == fields["ndr_id"]))
    if shipment is None:
        shipment = db.scalar(select(Shipment).where(Shipment.awb == fields["awb"]))

    if shipment is None:
        shipment = Shipment(
            ndr_id=fields["ndr_id"],
            awb=fields["awb"],
            tenant=tenant,
            status=fields["status"],
            reason_code=fields["reason_code"],
            language=fields["language"],
            customer_name=fields["customer_name"],
            customer_phone_hash=phone_hash,
            city=fields["city"],
            pincode=fields["pincode"],
            cod_amount=fields["cod_amount"],
            raw_meta={"reason_code": fields["reason_code"], "status": fields["status"]},
        )
        db.add(shipment)
        db.flush()
    else:
        shipment.status = fields["status"]
        shipment.reason_code = fields["reason_code"]
        shipment.language = fields["language"]
        shipment.customer_name = fields["customer_name"] or shipment.customer_name
        if phone_hash:
            shipment.customer_phone_hash = phone_hash
        if fields["city"]:
            shipment.city = fields["city"]
        if fields["pincode"]:
            shipment.pincode = fields["pincode"]
        if fields["cod_amount"] is not None:
            shipment.cod_amount = fields["cod_amount"]
        shipment.updated_at = utcnow()
        db.flush()

    conv = db.scalar(
        select(Conversation)
        .where(Conversation.shipment_id == shipment.id)
        .order_by(Conversation.created_at.desc())
    )
    created_conv = False
    if conv is None:
        opted_out = False
        if phone_hash:
            opted_out = (
                db.scalar(select(OptOut).where(OptOut.phone_hash == phone_hash)) is not None
            )
        conv = Conversation(
            shipment_id=shipment.id,
            awb=shipment.awb,
            state=ConversationState.OPTED_OUT if opted_out else ConversationState.NEW,
            language=shipment.language,
            reason_flow=normalize_reason_flow(shipment.reason_code),
            is_eval=is_eval,
        )
        db.add(conv)
        db.flush()
        db.add(
            Event(
                conversation_id=conv.id,
                awb=shipment.awb,
                event_type="ndr_received",
                payload={
                    "ndr_id": shipment.ndr_id,
                    "reason_code": shipment.reason_code,
                    "reason_flow": conv.reason_flow,
                    "language": shipment.language,
                    "suppressed_opt_out": opted_out,
                },
            )
        )
        created_conv = True

    db.commit()
    db.refresh(shipment)
    db.refresh(conv)
    return shipment, conv, created_conv


async def sync_open_ndrs(
    db: Session,
    tms: TMSClient,
    *,
    api_key: str,
    app_secret: str,
    tenant: str = "default",
) -> list[tuple[Shipment, Conversation, bool]]:
    """Poll open NDRs from TMS and upsert into Postgres/SQLite."""
    records = await tms.list_ndrs(api_key, status="open", per_page=50, priority="low")
    results: list[tuple[Shipment, Conversation, bool]] = []
    for rec in records:
        try:
            results.append(upsert_ndr(db, rec, app_secret=app_secret, tenant=tenant))
        except Exception:
            logger.exception("Failed to upsert NDR record")
    return results
