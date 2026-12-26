# Discovery Note — Dellivery NDR Rescue

> **Dataset status:** The pilot pack zip (`*dellivery_pack*.zip`) was not present in the workspace when this document was written. Reason codes, language distribution, and sample conversation patterns below are based on the implementation plan and live TMS sandbox contract and must be re-verified once the pack is unzipped into `data/`.

## 1. Users
- **End customers (COD buyers):** Receive a WhatsApp-style link (`/c/{signed_token}`) after a failed delivery attempt. Need a fast, polite flow in English, Hindi (Devanagari), Hinglish, or Tamil script to reschedule, fix an address, switch to prepaid, cancel, or opt out (`STOP`).
- **Ops agents:** Use `/console` to filter NDRs by status, reason, language, and needs-human; inspect the append-only timeline and outbox status; take over, reply manually, or release conversations back to the bot.
- **Ops leads / reviewers:** Track contact rate, resolution rate, rescued %, median time to resolve, and test new NDRs directly from the console.

## 2. Today's Process vs. Target Process
- **Today:** Failed deliveries (NDRs) sit open in the TMS until manual outbound calls resolve them or they lapse into costly RTOs (Return to Origin).
- **Target:** Poll open NDRs from the TMS (plus optional `ndr.created` webhook), send a template message with a signed chat link, collect customer intent via rules-first extraction (LLM fallback for intent only), read back a summary for explicit confirmation, and write idempotently to the TMS. Unknown write outcomes and ambiguous chats escalate to a human.

## 3. Core Metrics
- **Contact rate** = shipments with a customer reply / shipments messaged.
- **Resolution rate** = shipments with a confirmed outcome / shipments messaged.
- **Rescued %** = confirmed `reattempt`, `address`, or `prepaid` / shipments messaged.
- **Median time to resolve** = median duration from first outbound message to `RESOLVED`.
- **Week-1 rollout measures** (require real delivery outcomes): reply rate, re-attempt delivery success, RTO rate vs. holdout group, wrong-write count, human handover rate, opt-out rate.

## 4. Assumed Reason Code Mapping
Until the pilot pack is inspected, the agent normalizes common TMS reason codes into four flows:
- **Unreachable:** `unreachable`, `customer_unavailable`, `no_answer`, `phone_switched_off`, `door_locked`, `not_available`
- **Wrong address:** `wrong_address`, `incomplete_address`, `address_issue`, `address_not_found`, `incorrect_address`
- **Refused:** `refused`, `customer_refused`, `cod_refused`, `cash_not_ready`, `delivery_refused`
- **Not ordered:** `not_ordered`, `did_not_order`, `fake_order`, `cancelled_by_customer`, `unrecognized_order`

Unknown reason codes fall back cleanly to the general options menu (or human escalation).

## 5. Scope & Non-Scope
**In scope:**
- Idempotent async TMS client with per-key rate limiting (25 req/min headroom vs 30 req/min limit), retry on 429/5xx/timeout, pagination, and outbox verification on lost responses.
- Rules-first + LLM-intent state machine across `en`, `hi`, `hinglish`, `ta` with fixed templates only.
- IST date validation (today to +3 days, never Sunday) and pincode serviceability checks.
- Free-text address parsing in code (never sent to the LLM) and PII masking + log redaction.
- Signed customer web chat, password-protected HTMX ops console with CSRF protection, append-only timeline, single reminder loop, eval hooks (`/api/eval/conversations`), brand YAML config, and eval harness (`python -m evals.run`).

**Out of scope:**
- Real WhatsApp Business API / BSP integration (simulated via `/c/{signed_token}` mobile-width web chat).
- Refund/discount negotiation (explicitly prohibited; templates only).
- Outbound voice calls for non-responders (optional bonus only).
- Multi-tenant admin portal / RBAC beyond single password-protected ops console.

## 6. Key Risks & Mitigations
1. **Deadline conflict (26 vs 27 Dec):** Plan targets 26 Dec; keep commits clean and deployable early.
2. **Duplicate or lost TMS writes:** Unique SHA-256 outbox key sent as `Idempotency-Key`; on exhausted timeout/5xx, verify via `GET /v1/shipments/{awb}` and escalate `unknown` to `HUMAN`.
3. **Sunday re-attempt trap (27 Dec 2026 is a Sunday):** Enforced in `app/agent/dates.py` using `Asia/Kolkata`.
4. **LLM cost / hallucination / PII leakage:** Rules run first; daily call cap; PII masked before LLM; addresses parsed strictly in code; LLM only outputs structured intent JSON; replies come strictly from templates.
5. **Free-tier sleep & DB quota (Render + Neon):** `/health` skips DB; reminder loop keeps `next_due_at` in memory; state lives strictly in Postgres.
6. **Unverified sandbox `Idempotency-Key` behaviour:** Verify live against sandbox once credentials are configured.
