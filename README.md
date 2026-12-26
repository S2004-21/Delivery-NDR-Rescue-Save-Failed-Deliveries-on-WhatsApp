# Dellivery NDR Rescue

WhatsApp-style agent that rescues failed COD deliveries in English, Hindi (Devanagari), Hinglish, and Tamil script. The LLM only reads intent; a deterministic state machine decides and writes back idempotently. Includes a mobile-width customer chat, password-protected ops console with takeover, append-only timeline, outbox inspection, metrics, and eval hooks.

## Local Setup

```bash
python -m venv .venv
.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env      # macOS/Linux: cp .env.example .env
uvicorn app.main:app --reload
```

Open:
- Health check: `http://localhost:8000/health` (does **not** query the database)
- Ops console: `http://localhost:8000/console` (password from `CONSOLE_PASSWORD`, default `change-me` in `.env.example`)
- Customer chat: click **Open chat** from any NDR row in `/console` (or create one with **Create test NDR**).

## Environment Variables

| Variable | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy URL (`postgresql+psycopg://...` for Neon Postgres; `sqlite:///./ndr_rescue.db` for local dev) | `sqlite:///./ndr_rescue.db` |
| `TMS_BASE_URL` | Dellivery TMS sandbox base URL | `https://d2fx6o52qv8n2b.cloudfront.net` |
| `TMS_API_KEY` | Tenant bearer token for polling & sandbox NDR creation | `""` |
| `ANTHROPIC_API_KEY` | Optional Anthropic key for intent fallback (rules work without it) | `""` |
| `LLM_MODEL` | Low-cost Anthropic model for intent classification | `claude-haiku-4-5` |
| `MAX_LLM_CALLS_PER_DAY` | Daily safety cap on LLM calls | `500` |
| `ENABLE_EVAL_HOOKS` | Enable `/api/eval/conversations` endpoints | `false` |
| `CONSOLE_PASSWORD` | Password protecting `/console` | `change-me` |
| `APP_SECRET` | Secret for chat token signing, session/CSRF HMAC, phone hashing, and encrypting per-conversation eval keys | dev default |
| `REMINDER_AFTER_SECONDS` | Delay before sending the single reminder | `3600` |
| `POLL_INTERVAL_SECONDS` | Background TMS poll interval | `300` |
| `ENABLE_BACKGROUND_LOOPS` | Start in-memory reminder scheduler and TMS poller | `true` |
| `BRAND_CONFIG_PATH` | Path to brand YAML config | `brands/default.yaml` |

## Testing & Verification

```bash
ruff check .
pytest -q
python -m evals.run --file tests/fixtures/sample_eval.jsonl --out evals/report.md
```

### Eval Hooks (when `ENABLE_EVAL_HOOKS=true`)

```bash
curl -s -X POST http://localhost:8000/api/eval/conversations \
  -H "Content-Type: application/json" \
  -d '{"awb":"<AWB>","tms_api_key":"<KEY>"}'

curl -s -X POST http://localhost:8000/api/eval/conversations/<ID>/messages \
  -H "Content-Type: application/json" \
  -d '{"text":"kal shaam ko bhej do"}'
```

## Deployment (Free Tier: Render + Neon)

1. Create a **Neon** free Postgres database (do **not** use Render's free Postgres, which expires in 30 days).
2. Create a **Render** free Docker web service using `render.yaml` / `Dockerfile`.
3. Set `DATABASE_URL` with the `postgresql+psycopg://` prefix, plus `TMS_API_KEY`, `CONSOLE_PASSWORD`, `APP_SECRET`, and optionally `ANTHROPIC_API_KEY`.
4. `/health` never touches the database, and the reminder scheduler caches `next_due_at` in memory so Neon can sleep when idle.

## Known Limits & Unresolved Items

- The pilot pack zip (`*dellivery_pack*.zip`) has not been supplied yet, so reason-code mappings and eval fixtures are based on the implementation plan and should be verified against the real dataset once available.
- Live TMS sandbox behaviour for `Idempotency-Key` should be verified against a real tenant key once provisioned.
- Free-text address parsing runs strictly in code (never sent to the LLM) and should be benchmarked on real sample conversations.
- Confirm whether Render's terms allow external keep-alive pings before enabling a monitor.
- Deadline conflict (26 vs 27 Dec) remains to be confirmed with the organisers.

## Architecture & Decisions

- See [ARCHITECTURE.md](ARCHITECTURE.md) for system diagram, state machine, idempotency, rate limiting, and safety design.
- See [docs/discovery.md](docs/discovery.md) and [docs/decisions.md](docs/decisions.md) for scope and trade-offs.
