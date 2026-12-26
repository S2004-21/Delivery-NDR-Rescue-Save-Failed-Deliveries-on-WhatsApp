"""Background reminder scheduler with in-memory next_due_at so Neon Postgres can sleep."""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.dates import format_valid_dates, valid_delivery_dates
from app.agent.templates import render_template
from app.brand import BrandConfig
from app.db import get_session_factory
from app.models import Conversation, ConversationState, Event, Message, utcnow

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def compute_next_reminder_due(db: Session) -> datetime | None:
    """Query the single earliest reminder_due_at across active conversations."""
    row = db.scalar(
        select(Conversation.reminder_due_at)
        .where(
            Conversation.reminder_due_at.is_not(None),
            Conversation.reminder_sent.is_(False),
            Conversation.human_takeover.is_(False),
            Conversation.state.in_(list(ConversationState.ACTIVE)),
        )
        .order_by(Conversation.reminder_due_at.asc())
        .limit(1)
    )
    return _as_utc(row)


def send_due_reminders(db: Session, brand: BrandConfig, *, now: datetime | None = None) -> int:
    """Claim due reminder rows and send exactly ONE reminder each."""
    ts = _as_utc(now) or utcnow()
    due_convs = list(
        db.scalars(
            select(Conversation).where(
                Conversation.reminder_due_at.is_not(None),
                Conversation.reminder_due_at <= ts,
                Conversation.reminder_sent.is_(False),
                Conversation.human_takeover.is_(False),
                Conversation.state.in_(list(ConversationState.ACTIVE)),
            )
        ).all()
    )
    sent_count = 0
    valid_dates_str = format_valid_dates(
        valid_delivery_dates(
            max_days_ahead=brand.max_reattempt_days_ahead,
            disallow_sunday=brand.disallow_sunday,
        )
    )
    for conv in due_convs:
        # Guard against race conditions where customer replied just before claim
        if conv.first_customer_reply_at is not None or conv.reminder_sent or conv.human_takeover:
            conv.reminder_due_at = None
            continue
        body = render_template(
            "reminder",
            conv.language,
            awb=conv.awb,
            valid_dates=valid_dates_str,
        )
        dedupe_key = f"reminder:{conv.id}"
        conv.reminder_sent = True
        conv.reminder_due_at = None
        conv.updated_at = ts
        db.add(
            Message(
                conversation_id=conv.id,
                direction="outbound",
                sender="agent",
                body=body,
                template_key="reminder",
                dedupe_key=dedupe_key,
            )
        )
        db.add(
            Event(
                conversation_id=conv.id,
                awb=conv.awb,
                event_type="reminder_sent",
                payload={"template_key": "reminder"},
            )
        )
        sent_count += 1
    if due_convs:
        db.commit()
    return sent_count


class ReminderScheduler:
    """Tracks next_due_at in memory so the database is NOT polled when idle."""

    def __init__(self, brand: BrandConfig) -> None:
        self.brand = brand
        self._next_due: datetime | None = None
        self._wakeup = asyncio.Event()

    def notify(self, due_at: datetime | None) -> None:
        due_utc = _as_utc(due_at)
        if due_utc is None:
            return
        if self._next_due is None or due_utc < self._next_due:
            self._next_due = due_utc
            self._wakeup.set()

    def refresh_from_db(self) -> None:
        with get_session_factory()() as db:
            self._next_due = compute_next_reminder_due(db)

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        try:
            self.refresh_from_db()
        except Exception:
            logger.exception("Failed initial reminder load from DB")

        while not stop_event.is_set():
            self._wakeup.clear()
            if self._next_due is None:
                # Sleep indefinitely until a new conversation schedules a reminder or shutdown
                wait_tasks = [
                    asyncio.create_task(self._wakeup.wait()),
                    asyncio.create_task(stop_event.wait()),
                ]
                done, pending = await asyncio.wait(wait_tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in pending:
                    task.cancel()
                continue

            now = utcnow()
            delay = (_as_utc(self._next_due) - now).total_seconds()  # type: ignore[operator]
            if delay > 0:
                try:
                    await asyncio.wait_for(self._wakeup.wait(), timeout=min(delay, 3600.0))
                    continue
                except TimeoutError:
                    pass
                if stop_event.is_set():
                    break

            try:
                with get_session_factory()() as db:
                    sent = send_due_reminders(db, self.brand)
                    if sent:
                        logger.info("Sent %d reminder(s)", sent)
                    self._next_due = compute_next_reminder_due(db)
            except Exception:
                logger.exception("Reminder tick failed")
                await asyncio.sleep(30)
