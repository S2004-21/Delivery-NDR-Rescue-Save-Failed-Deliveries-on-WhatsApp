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

## Still unresolved
- Deadline: 26 or 27 December.
- Real reason codes and conversation patterns (the dataset has not been read).
- Whether the TMS sandbox honours `Idempotency-Key` (test in Phase 1).
- Whether Render's terms allow a keep-alive ping.
- Whether address parsing in code is accurate enough on the sample conversations.
