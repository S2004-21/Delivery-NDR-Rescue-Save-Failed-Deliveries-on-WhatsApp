"""SQLAlchemy 2 models for NDR Rescue."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_uuid() -> str:
    return uuid.uuid4().hex


class ConversationState:
    NEW = "NEW"
    AWAITING_REPLY = "AWAITING_REPLY"
    COLLECTING = "COLLECTING"
    AWAITING_CONFIRM = "AWAITING_CONFIRM"
    WRITING = "WRITING"
    RESOLVED = "RESOLVED"
    OPTED_OUT = "OPTED_OUT"
    HUMAN = "HUMAN"
    CLOSED = "CLOSED"

    TERMINAL = {RESOLVED, OPTED_OUT, CLOSED}
    ACTIVE = {NEW, AWAITING_REPLY, COLLECTING, AWAITING_CONFIRM, WRITING}


class OutboxStatus:
    PENDING = "pending"
    IN_FLIGHT = "in_flight"
    CONFIRMED = "confirmed"
    FAILED = "failed"
    UNKNOWN = "unknown"


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    ndr_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    awb: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    tenant: Mapped[str] = mapped_column(String(64), default="default", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="open", index=True, nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), default="unknown", index=True, nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", index=True, nullable=False)
    customer_name: Mapped[str] = mapped_column(String(160), default="Customer", nullable=False)
    customer_phone_hash: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)
    cod_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan"
    )


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    shipment_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("shipments.id", ondelete="CASCADE"), index=True, nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    state: Mapped[str] = mapped_column(
        String(32), default=ConversationState.NEW, index=True, nullable=False
    )
    language: Mapped[str] = mapped_column(String(16), default="en", index=True, nullable=False)
    reason_flow: Mapped[str] = mapped_column(String(32), default="general", nullable=False)
    unclear_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    refusal_offered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    needs_human_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Collected structured data (never sent raw to LLM)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # Pending write action awaiting customer confirmation
    pending_action: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    confirmed_outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Encrypted per-conversation TMS API key (e.g., from eval hooks)
    encrypted_tms_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_eval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Reminder scheduling (next due time cached in memory to let Neon sleep)
    reminder_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True, nullable=True
    )
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    first_outbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_customer_reply_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    shipment: Mapped[Shipment] = relationship(back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
    )
    events: Mapped[list["Event"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Event.created_at",
    )
    outbox_rows: Mapped[list["Outbox"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Outbox.created_at",
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "dedupe_key", name="uq_message_conv_dedupe"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # inbound | outbound
    sender: Mapped[str] = mapped_column(String(16), nullable=False)  # customer | agent | human | system
    body: Mapped[str] = mapped_column(Text, nullable=False)
    template_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Event(Base):
    """Append-only audit timeline."""

    __tablename__ = "events"
    __table_args__ = (Index("ix_events_conv_created", "conversation_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    conversation: Mapped[Conversation] = relationship(back_populates="events")


class Outbox(Base):
    """Idempotent write-back outbox."""

    __tablename__ = "outbox"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    conversation_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ndr_id: Mapped[str] = mapped_column(String(128), nullable=False)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default=OutboxStatus.PENDING, index=True, nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    conversation: Mapped[Conversation] = relationship(back_populates="outbox_rows")


class OptOut(Base):
    """Suppressed customers stored as keyed phone hash."""

    __tablename__ = "optouts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    phone_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    awb: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str] = mapped_column(String(64), default="customer_stop", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class LLMUsageLog(Base):
    """Daily LLM token & call usage tracking for budget enforcement and cost reports."""

    __tablename__ = "llm_usage"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_uuid)
    day_utc: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
