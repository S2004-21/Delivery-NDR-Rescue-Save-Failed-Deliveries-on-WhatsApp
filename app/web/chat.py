"""Customer-facing WhatsApp-style web chat at /c/{signed_token}."""

from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crypto import verify_chat_token
from app.db import get_db
from app.models import Conversation, ConversationState, Message, Shipment
from app.orchestrator import ensure_welcome_message, handle_inbound_message

router = APIRouter()
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _get_conversation_by_token(token: str, db: Session, request: Request) -> tuple[Conversation, Shipment]:
    settings = request.app.state.settings
    conv_id = verify_chat_token(token, settings.app_secret)
    if not conv_id:
        raise HTTPException(status_code=404, detail="Invalid chat link")
    conv = db.scalar(select(Conversation).where(Conversation.id == conv_id))
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    shipment = db.scalar(select(Shipment).where(Shipment.id == conv.shipment_id))
    if shipment is None:
        raise HTTPException(status_code=404, detail="Shipment not found")
    return conv, shipment


@router.get("/c/{token}", response_class=HTMLResponse)
def chat_page(token: str, request: Request, db: Session = Depends(get_db)):
    conv, shipment = _get_conversation_by_token(token, db, request)
    if conv.state == ConversationState.NEW:
        ensure_welcome_message(
            db,
            conv,
            shipment,
            brand=request.app.state.brand,
            settings=request.app.state.settings,
            scheduler=request.app.state.reminder_scheduler,
        )
        db.refresh(conv)
    messages = list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.asc())
        ).all()
    )
    return templates.TemplateResponse(
        request=request,
        name="chat.html",
        context={
            "token": token,
            "conv": conv,
            "shipment": shipment,
            "messages": messages,
            "brand_name": request.app.state.brand.brand_name,
        },
    )


@router.get("/c/{token}/messages", response_class=HTMLResponse)
def chat_messages_partial(token: str, request: Request, db: Session = Depends(get_db)):
    conv, shipment = _get_conversation_by_token(token, db, request)
    messages = list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.asc())
        ).all()
    )
    return templates.TemplateResponse(
        request=request,
        name="partials/chat_messages.html",
        context={
            "conv": conv,
            "shipment": shipment,
            "messages": messages,
        },
    )


@router.post("/c/{token}/messages")
async def chat_send_message(
    token: str,
    request: Request,
    text: str = Form(...),
    client_msg_id: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    conv, shipment = _get_conversation_by_token(token, db, request)
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    if len(clean_text) > 1000:
        clean_text = clean_text[:1000]

    result = await handle_inbound_message(
        db,
        request.app.state.tms_client,
        conv.id,
        clean_text,
        brand=request.app.state.brand,
        settings=request.app.state.settings,
        dedupe_key=client_msg_id,
    )
    if "application/json" in (request.headers.get("accept") or "").lower():
        return JSONResponse(result)

    db.refresh(conv)
    messages = list(
        db.scalars(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(Message.created_at.asc())
        ).all()
    )
    return templates.TemplateResponse(
        request=request,
        name="partials/chat_messages.html",
        context={
            "conv": conv,
            "shipment": shipment,
            "messages": messages,
        },
    )
