"""Password-protected ops console with filters, timeline, takeover, metrics, and CSRF protection."""

import hmac
import logging
import statistics
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crypto import (
    make_chat_token,
    make_csrf_token,
    make_session_token,
    verify_csrf_token,
    verify_session_token,
)
from app.db import get_db
from app.models import (
    Conversation,
    ConversationState,
    Event,
    Message,
    Outbox,
    Shipment,
    utcnow,
)
from app.orchestrator import ensure_welcome_message
from app.tms.client import TMSError
from app.tms.sync import sync_open_ndrs, upsert_ndr

logger = logging.getLogger(__name__)
router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

SESSION_COOKIE = "ndr_console_session"
RESCUED_OUTCOMES = {"reattempt", "address", "prepaid"}


def _get_session(request: Request) -> str | None:
    token = request.cookies.get(SESSION_COOKIE)
    subject = verify_session_token(token, request.app.state.settings.app_secret)
    if not subject:
        return None
    return token


def _require_auth(request: Request) -> str:
    session_token = _get_session(request)
    if not session_token:
        raise HTTPException(status_code=303, headers={"Location": "/console/login"})
    return session_token


def _verify_csrf(request: Request, session_token: str, csrf_token: str) -> None:
    if not verify_csrf_token(csrf_token, session_token, request.app.state.settings.app_secret):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")


def compute_metrics(db: Session) -> dict[str, Any]:
    convs = list(db.scalars(select(Conversation)).all())
    messaged = [c for c in convs if c.first_outbound_at is not None]
    total_messaged = len(messaged)
    contacted = [c for c in messaged if c.first_customer_reply_at is not None]
    resolved = [c for c in messaged if c.state == ConversationState.RESOLVED]
    rescued = [c for c in resolved if c.confirmed_outcome in RESCUED_OUTCOMES]
    needs_human = [
        c for c in convs if c.state == ConversationState.HUMAN or c.human_takeover
    ]

    durations_min: list[float] = []
    for c in resolved:
        if c.first_outbound_at and c.resolved_at:
            start = c.first_outbound_at
            end = c.resolved_at
            if start.tzinfo is None or end.tzinfo is None:
                delta_s = (end.replace(tzinfo=None) - start.replace(tzinfo=None)).total_seconds()
            else:
                delta_s = (end - start).total_seconds()
            if delta_s >= 0:
                durations_min.append(delta_s / 60.0)

    def pct(num: int, den: int) -> float:
        return round((num / den) * 100.0, 1) if den > 0 else 0.0

    return {
        "total_conversations": len(convs),
        "total_messaged": total_messaged,
        "contacted_count": len(contacted),
        "contact_rate": pct(len(contacted), total_messaged),
        "resolved_count": len(resolved),
        "resolution_rate": pct(len(resolved), total_messaged),
        "rescued_count": len(rescued),
        "rescued_rate": pct(len(rescued), total_messaged),
        "needs_human_count": len(needs_human),
        "median_minutes_to_resolve": (
            round(statistics.median(durations_min), 1) if durations_min else None
        ),
    }


@router.get("/console/login", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": None, "brand_name": request.app.state.brand.brand_name},
    )


@router.post("/console/login")
def login_submit(request: Request, password: str = Form(...)):
    settings = request.app.state.settings
    expected = settings.console_password or ""
    if not expected or not hmac.compare_digest(password, expected):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"error": "Invalid password.", "brand_name": request.app.state.brand.brand_name},
            status_code=401,
        )
    token = make_session_token("ops", settings.app_secret)
    resp = RedirectResponse(url="/console", status_code=303)
    resp.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24,
    )
    return resp


@router.post("/console/logout")
def logout_submit():
    resp = RedirectResponse(url="/console/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@router.get("/console", response_class=HTMLResponse)
def console_dashboard(
    request: Request,
    status: str = "",
    reason: str = "",
    language: str = "",
    needs_human: str = "",
    notice: str = "",
    db: Session = Depends(get_db),
):
    session_token = _get_session(request)
    if not session_token:
        return RedirectResponse(url="/console/login", status_code=303)

    stmt = (
        select(Conversation, Shipment)
        .join(Shipment, Conversation.shipment_id == Shipment.id)
        .order_by(Conversation.updated_at.desc())
    )
    if status:
        stmt = stmt.where(Conversation.state == status)
    if reason:
        stmt = stmt.where(Conversation.reason_flow == reason)
    if language:
        stmt = stmt.where(Conversation.language == language)
    if needs_human == "1":
        stmt = stmt.where(
            (Conversation.state == ConversationState.HUMAN) | (Conversation.human_takeover.is_(True))
        )

    rows = db.execute(stmt.limit(200)).all()
    items = [
        {
            "conv": conv,
            "shipment": shipment,
            "chat_url": f"/c/{make_chat_token(conv.id, request.app.state.settings.app_secret)}",
        }
        for conv, shipment in rows
    ]
    metrics = compute_metrics(db)
    csrf_token = make_csrf_token(session_token, request.app.state.settings.app_secret)

    return templates.TemplateResponse(
        request=request,
        name="console_list.html",
        context={
            "items": items,
            "metrics": metrics,
            "filters": {
                "status": status,
                "reason": reason,
                "language": language,
                "needs_human": needs_human,
            },
            "csrf_token": csrf_token,
            "notice": notice,
            "brand_name": request.app.state.brand.brand_name,
            "has_tms_key": bool(request.app.state.settings.tms_api_key),
        },
    )


@router.get("/console/conversations/{conv_id}", response_class=HTMLResponse)
def console_detail(conv_id: str, request: Request, db: Session = Depends(get_db)):
    session_token = _get_session(request)
    if not session_token:
        return RedirectResponse(url="/console/login", status_code=303)

    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.scalar(select(Shipment).where(Shipment.id == conv.shipment_id))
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
    csrf_token = make_csrf_token(session_token, request.app.state.settings.app_secret)
    chat_url = f"/c/{make_chat_token(conv.id, request.app.state.settings.app_secret)}"

    return templates.TemplateResponse(
        request=request,
        name="console_detail.html",
        context={
            "conv": conv,
            "shipment": shipment,
            "messages": messages,
            "events": events,
            "outbox_rows": outbox_rows,
            "csrf_token": csrf_token,
            "chat_url": chat_url,
            "brand_name": request.app.state.brand.brand_name,
        },
    )


@router.post("/console/conversations/{conv_id}/takeover")
def console_takeover(
    conv_id: str,
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    session_token = _require_auth(request)
    _verify_csrf(request, session_token, csrf_token)
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.human_takeover = True
    conv.reminder_due_at = None
    prev = conv.state
    conv.state = ConversationState.HUMAN
    conv.updated_at = utcnow()
    db.add(
        Event(
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="human_takeover",
            payload={"from": prev, "to": ConversationState.HUMAN},
        )
    )
    db.commit()
    return RedirectResponse(url=f"/console/conversations/{conv.id}", status_code=303)


@router.post("/console/conversations/{conv_id}/release")
def console_release(
    conv_id: str,
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    session_token = _require_auth(request)
    _verify_csrf(request, session_token, csrf_token)
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.human_takeover = False
    conv.needs_human_reason = None
    if conv.state == ConversationState.HUMAN:
        conv.state = ConversationState.AWAITING_REPLY
    conv.updated_at = utcnow()
    db.add(
        Event(
            conversation_id=conv.id,
            awb=conv.awb,
            event_type="human_released",
            payload={"to": conv.state},
        )
    )
    db.commit()
    return RedirectResponse(url=f"/console/conversations/{conv.id}", status_code=303)


@router.post("/console/conversations/{conv_id}/reply")
def console_human_reply(
    conv_id: str,
    request: Request,
    csrf_token: str = Form(...),
    body: str = Form(...),
    db: Session = Depends(get_db),
):
    session_token = _require_auth(request)
    _verify_csrf(request, session_token, csrf_token)
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    clean = body.strip()
    if clean:
        conv.human_takeover = True
        conv.reminder_due_at = None
        conv.updated_at = utcnow()
        db.add(
            Message(
                conversation_id=conv.id,
                direction="outbound",
                sender="human",
                body=clean[:2000],
            )
        )
        db.add(
            Event(
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="human_reply",
                payload={"length": len(clean)},
            )
        )
        db.commit()
    return RedirectResponse(url=f"/console/conversations/{conv.id}", status_code=303)


@router.post("/console/ndr/test")
async def create_test_ndr(
    request: Request,
    csrf_token: str = Form(...),
    reason_code: str = Form(default="unreachable"),
    language: str = Form(default="en"),
    customer_name: str = Form(default="Demo Customer"),
    db: Session = Depends(get_db),
):
    session_token = _require_auth(request)
    _verify_csrf(request, session_token, csrf_token)
    settings = request.app.state.settings
    record: dict[str, Any] | None = None

    if settings.tms_api_key:
        try:
            created = await request.app.state.tms_client.create_sandbox_ndr(
                settings.tms_api_key,
                reason_code=reason_code,
                language=language,
                customer_name=customer_name.strip() or "Demo Customer",
            )
            record = created.get("ndr") if isinstance(created.get("ndr"), dict) else created
            record.setdefault("reason_code", reason_code)
            record.setdefault("language", language)
            record.setdefault("customer_name", customer_name.strip() or "Demo Customer")
        except TMSError as exc:
            logger.warning("TMS sandbox NDR create failed (%s); falling back to local demo", exc)

    if record is None:
        short = uuid.uuid4().hex[:8].upper()
        record = {
            "id": f"DEMO-NDR-{short}",
            "awb": f"AWB-{short}",
            "status": "open",
            "reason_code": reason_code,
            "language": language,
            "customer_name": customer_name.strip() or "Demo Customer",
            "customer_phone": f"98{uuid.uuid4().int % 10**8:08d}",
            "cod_amount": 799,
        }

    shipment, conv, _ = upsert_ndr(db, record, app_secret=settings.app_secret, tenant="sandbox")
    ensure_welcome_message(
        db,
        conv,
        shipment,
        brand=request.app.state.brand,
        settings=settings,
        scheduler=request.app.state.reminder_scheduler,
    )
    return RedirectResponse(url=f"/console/conversations/{conv.id}", status_code=303)


@router.post("/console/sync")
async def trigger_sync(
    request: Request,
    csrf_token: str = Form(...),
    db: Session = Depends(get_db),
):
    session_token = _require_auth(request)
    _verify_csrf(request, session_token, csrf_token)
    settings = request.app.state.settings
    if not settings.tms_api_key:
        return RedirectResponse(url="/console?notice=TMS_API_KEY+not+configured", status_code=303)
    try:
        synced = await sync_open_ndrs(
            db,
            request.app.state.tms_client,
            api_key=settings.tms_api_key,
            app_secret=settings.app_secret,
        )
        for shipment, conv, created in synced:
            if created:
                ensure_welcome_message(
                    db,
                    conv,
                    shipment,
                    brand=request.app.state.brand,
                    settings=settings,
                    scheduler=request.app.state.reminder_scheduler,
                )
        return RedirectResponse(
            url=f"/console?notice=Synced+{len(synced)}+open+NDR(s)", status_code=303
        )
    except TMSError:
        return RedirectResponse(url="/console?notice=TMS+sync+failed", status_code=303)
