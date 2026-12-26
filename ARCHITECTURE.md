# Architecture — Dellivery NDR Rescue

## System Overview

```
TMS sandbox ── poll / webhook ──► ingest ──► orchestrator (state machine)
     ▲                                          │        ▲
     │                                          ▼        │
  TMS client ◄── outbox (idempotent)     templates   extractor (rules, then LLM)
 (retry, limit)                                 │        ▲
                                                ▼        │
                              web chat / eval hooks ── customer
                              Postgres ◄── timeline ──► ops console
```

**Core principle: the LLM reads, code decides.**
- The LLM only returns structured JSON intent (`reschedule`, `address`, `prepaid`, `cancel`, `refuse`, `question`, `abuse`, `off_topic`, `unclear`).
- Python validates it with Pydantic, enforces business rules, writes to the TMS through an idempotent outbox, and renders fixed templates in `en`, `hi`, `hinglish`, or `ta`.
- Free-text replies during address collection are parsed strictly in code (`app/agent/safety.py`) and never sent to the LLM.

## Data Model (`app/models.py`)

```mermaid
erDiagram
    shipments ||--o{ conversations : has
    conversations ||--o{ messages : contains
    conversations ||--o{ events : logs
    conversations ||--o{ outbox : tracks
```

| Table | Purpose & Key Columns |
|---|---|
| `shipments` | Unique `ndr_id` and `awb`, `tenant`, `status`, `reason_code`, `language`, `customer_name`, `customer_phone_hash`, `city`, `pincode`, `cod_amount`. |
| `conversations` | FK `shipment_id`, `awb`, `state`, `language`, `reason_flow`, `unclear_count`, `refusal_offered`, `human_takeover`, `needs_human_reason`, `context` (JSON), `pending_action` (JSON), `confirmed_outcome`, `encrypted_tms_api_key`, `is_eval`, `reminder_due_at`, `reminder_sent`, `first_outbound_at`, `first_customer_reply_at`, `resolved_at`. |
| `messages` | FK `conversation_id`, `direction` (`inbound`/`outbound`), `sender` (`customer`/`agent`/`human`), `body`, `template_key`, unique `(conversation_id, dedupe_key)`. |
| `events` | Append-only audit timeline (`conversation_id`, `awb`, `event_type`, `payload` JSON, `created_at`). |
| `outbox` | Unique SHA-256 `idempotency_key`, FK `conversation_id`, `ndr_id`, `awb`, `action`, `payload` JSON, `status` (`pending`/`in_flight`/`confirmed`/`failed`/`unknown`), `attempts`, `http_status`, `response_body`, `error_message`. |
| `optouts` | Unique keyed `phone_hash`, `awb`, `reason` for suppression across future NDRs. |
| `llm_usage` | Daily token/call counter (`day_utc`, `conversation_id`, `model`, `input_tokens`, `output_tokens`, `status`) for budget caps and cost reporting. |

## State Machine

```
NEW → AWAITING_REPLY → COLLECTING → AWAITING_CONFIRM → WRITING → RESOLVED
Any state → OPTED_OUT | HUMAN | CLOSED
```

Key transitions:
- `STOP` (English / Hindi / Hinglish / Tamil) in any state → `OPTED_OUT`, writes opt-out to TMS, records keyed phone hash in `optouts`, cancels reminders.
- Abuse in any active state → `CLOSED` politely, **never** triggers RTO.
- Prompt injection / refund asks → fixed policy template, **never** promises refunds or discounts.
- Refused orders offer reschedule or prepaid **once** before confirming RTO.
- Unclear twice → `HUMAN` handover.
- Unserviceable pincode → `HUMAN` handover.
- Write happens **only** after explicit confirmation (`YES` / `ok` / `haan` / `हाँ` / `ஆம்`) of a read-back summary.

## IST Date Validation

`app/agent/dates.py` evaluates dates in `Asia/Kolkata`:
- Allowed window: today to `+3` days IST (`max_reattempt_days_ahead` from `brands/default.yaml`).
- Sundays are rejected (e.g. `2026-12-27` is a Sunday).
- Negated corrections like `kal nahi, parso shaam` strip the negated phrase before parsing.
- `kal` is treated as tomorrow per the implementation plan.

## Idempotent Outbox & Reconciliation

`app/tms/outbox.py`:
1. Computes `idempotency_key = sha256(tenant|ndr_id|action|canonical_json(payload))`.
2. Inserts an `outbox` row before issuing the HTTP call. Duplicate confirmed writes return immediately without hitting the TMS again.
3. Sends `Idempotency-Key` on every retry attempt.
4. On exhausted timeout/5xx/429, calls `GET /v1/shipments/{awb}` to inspect status and timeline:
   - Positive match → marked `confirmed`.
   - No evidence or verification failure → marked `unknown` and handed over to `HUMAN`. Never reports success without proof.

## Rate Limiting & Retries

- Per-key async token bucket (`app/tms/ratelimit.py`) defaulting to 25 req/min (headroom below the 30 req/min TMS limit).
- Customer-triggered calls (`priority="high"`) jump ahead of background sync (`priority="low"`).
- Retries 429 (honouring `Retry-After`), 5xx, and transport timeouts with exponential backoff and jitter; never retries other 4xx.

## Security & Privacy

- **PII masking (`app/agent/safety.py`):** Masks email, phone, pincode, customer name, and house/flat numbers before any LLM call.
- **Addresses stay local:** Free-text addresses are parsed purely in Python and never reach the LLM.
- **Log redaction (`app/logging_utils.py`):** Scrubs API keys (`sk-ant-...`), Bearer tokens, emails, phones, and pincodes from log records.
- **Encrypted eval keys (`app/crypto.py`):** Encrypt-then-MAC (HMAC-SHA256 CTR + tag) bound to conversation ID as AAD; never returned or logged.
- **Web security:** Jinja2 autoescape for all customer text, password-protected ops console with signed `HttpOnly; SameSite=Lax` cookie, and per-session HMAC CSRF tokens on all console POST actions.

## Free-Tier Hosting Optimisations

- `/health` never touches the database.
- `ReminderScheduler` caches the earliest `reminder_due_at` in memory and reloads once at startup so Neon Postgres can sleep when idle.
- All state lives in Postgres (no reliance on ephemeral local disk).

## Trade-offs

- **SQLite compatibility alongside Postgres:** Uses standard SQLAlchemy 2 types + `with_for_update()` only on Postgres so local tests run fast without Docker.
- **Stdlib authenticated encryption:** Avoids extra native crypto wheels while keeping eval hook API keys encrypted and bound to their conversation.
- **Polling primary + webhook endpoint included:** Polling catches pre-existing open NDRs; `POST /webhooks/tms` handles `ndr.created` pushes when registered.
