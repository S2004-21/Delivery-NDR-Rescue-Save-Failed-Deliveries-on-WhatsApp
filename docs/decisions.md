# Decisions

Status: "chosen" was your answer. "Assumed" is my recommendation, accepted or not yet discussed.

| Decision | Status | Reason |
|---|---|---|
| Python, FastAPI, Jinja/HTMX, Postgres | Assumed | One service, less code to write and explain |
| Free hosting: Render web service and Neon Postgres | Chosen (free); providers assumed | No hosting cost; accepts some sleep risk |
| Small prepaid LLM credit with a spending limit | Assumed | Reviewers can use the app until 31 Jan |
| Fixed reply templates; the model only reads intent | Assumed | The bot cannot invent refunds or discounts |
| Poll the TMS first, webhook only if time remains | Assumed | Polling is needed for existing NDRs anyway |
| Free-text addresses parsed in code, not sent to the model | Assumed | Keeps addresses out of prompts |
| Abuse closes the chat but never causes an RTO | Assumed | Anger is not a cancellation |
| Write only after the customer confirms | Assumed | Avoids wrong reschedules |
| Unknown write result goes to a human | Assumed | Never report success without proof |

## Implementation Notes
- Local dev and unit tests can use SQLite (`sqlite:///...`) via the same SQLAlchemy 2 models; production uses Neon Postgres (`postgresql+psycopg://...`).
- `/health` never queries the database and the reminder loop tracks `next_due_at` in memory (reloading once at startup) so Neon can sleep when idle.
- Eval hook API keys are encrypted at rest with a key derived from `APP_SECRET` and bound to the conversation; they are never logged.
- LLM calls use a daily call cap (`MAX_LLM_CALLS_PER_DAY`) and graceful rule/numbered-choice fallback if `ANTHROPIC_API_KEY` is absent or the API errors.
- `POST /webhooks/tms` is implemented alongside TMS polling so either ingestion path works.

## Still unresolved
- Deadline: 26 or 27 December.
- Real reason codes and conversation patterns (the dataset has not been read).
- Whether the TMS sandbox honours `Idempotency-Key` (verify live against sandbox).
- Whether Render's terms allow a keep-alive ping.
- Whether address parsing in code is accurate enough on the sample conversations.
