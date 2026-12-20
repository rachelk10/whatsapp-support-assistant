# Project instructions: customer service bot for a wig maker (פאנית)

This repository builds a WhatsApp customer-service bot. It answers customers while the secretary is unavailable, collects inquiry details and hands them to the secretary.

## Read first, every task

1. The build document is imported below, so it is always in context. It is the source of truth for the first version.
2. If `docs/BUILD.md` and `docs/spec/` disagree, `docs/BUILD.md` wins.
3. `docs/spec/` is the full specification (version 3.1), split by section. Do not read it all. Open only the file for the section the task needs (see `docs/spec/README.md`). If a detail is missing in both places, ask; do not guess.

## How to work

- Build one stage at a time, in the order of "Build order" in `docs/BUILD.md`. Finish a stage with tests that pass before starting the next.
- A task is usually "stage N". Do only that stage. Do not start later stages or prepare for them beyond what the stage needs.
- Business logic (pipeline, Workflow, answer checks, bot hours) must not depend on the channel. WhatsApp is added only in stage 7.
- Keep changes small and reviewable. Write tests for logic with a real risk of error: answer checks, bot hours and exceptions, message processing, secretary priority, update-versus-new inquiry.

## Hard rules

- Do not add anything listed under "Outside the first version" in `docs/BUILD.md`, even if it looks easy.
- Do not add Redis, a message queue or a general job Scheduler. One Worker process scans timers once a minute.
- The model never produces a price, date, promise or contact detail. Answer checks in code run before every free-form bot message is written to the Outbox. Do not weaken them.
- A received message must not be lost or sent twice, including after a restart. Save before processing; write the outgoing message and the state update in one transaction.
- Conversation state lives in the database, not in process memory.
- `is_bot_active(now)` is the single source of truth for bot hours. Do not duplicate hours logic elsewhere.
- Message wording (templates), the business name, hours, caps and the model name are settings or config files, not hard-coded.
- No message content or personal data in general logs. `LLMCallLog` stores metadata only.
- Secrets only in environment variables. Never commit `.env`. Never write keys into code or logs.
- Customer-facing text is Hebrew. The UI is Hebrew, right-to-left. Code, comments, identifiers and commit messages are English.

## Stack

Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 with Alembic, PostgreSQL 16 (no pgvector in v1), OpenAI API with structured output behind an LLM Provider layer, React with TypeScript and Vite, generic SMTP, S3-compatible storage (MinIO locally), pytest, Docker Compose (`api`, `worker`, `db`, `frontend`). A library may be replaced with a short written justification.

## When to stop and ask

- A requirement is unclear or contradicts another one.
- A task seems to need something from the "Outside the first version" list.
- An open decision in `docs/BUILD.md` blocks the task (for example the LLM provider, or the WhatsApp number option).

## Build document (always loaded)

@docs/BUILD.md
