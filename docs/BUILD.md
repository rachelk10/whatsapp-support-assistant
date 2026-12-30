# Build Document: Customer Service Bot for a Wig Maker (פאנית)

Status: v1 build scope. English translation of the Hebrew build document. This file is the **source of truth for the first version**. Where it differs from `docs/spec/` (specification 3.1), this file wins.

Customer-facing text (templates, bot messages) is Hebrew in production. Hebrew strings quoted below are the default wording; they live in the database or config files, not in code.

## 1. Purpose and scope

The first version is a WhatsApp bot that answers customers during hours when the secretary is unavailable, collects inquiry details and hands the inquiry to the secretary. This document is meant to be open while writing code. The full detail is in specification 3.1 (`docs/spec/`).

**Written in code in the first version:**

- Detail collection for three flows: buying a wig (purchase), upgrading or recoloring (upgrade), and styling (styling).
- General questions and price questions, answered from the approved knowledge base only.
- Complaint and refund: urgent handoff to the secretary and an email alert.
- Everything else (order status, appointment change or cancellation, request for a representative, unclear message): an inquiry to the secretary with a short summary.
- Bot hours based on weekly work hours and manual exceptions, a manual switch, and the bot leaving a conversation the secretary wrote in.
- A minimal secretary interface, a test chat, and at the end the WhatsApp Cloud API connection.

**Principles:**

- The Backend controls the process. The model understands and phrases; the server decides the next step and creates the inquiry.
- The bot does not give a price, date or commitment that is not in the approved knowledge base.
- A received message is not lost and not sent twice, even after a server restart.
- Conversation state is stored in the database, not in process memory.

## 2. Instructions for the building agent and technical frame

**Instructions for the building agent.**

- Build in the order of section 12 ("Build order"), one stage at a time, and finish each stage with tests that run before moving to the next.
- Do not add a capability from the "Outside the first version" list (section 13), even if it looks easy. Details missing here appear in specification 3.1 (`docs/spec/`). If it is unclear there as well, ask; do not guess.
- The business logic (the pipeline, the Workflow, the answer checks and bot hours) does not depend on the channel. WhatsApp is added only in stage 7.
- A price, date, promise or contact detail is never produced by the model. The answer checks in code are the last line of defense and are not a substitute for instructions in the prompt.
- Template wording, the business name, hours and caps are settings in the database or config files, not hard-coded.

**Technical defaults.** A library may be replaced with a short justification, but do not add Redis, a message queue or a general Scheduler.

- Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 and Alembic for migrations.
- PostgreSQL 16. The pgvector extension is not installed in the first version.
- OpenAI API with structured output, behind an LLM Provider layer. The model name is in a config file.
- React with TypeScript and Vite, Hebrew and right-to-left.
- Authentication through a well-known FastAPI authentication library, and MFA (TOTP) for the `owner` role.
- Email through generic SMTP, with connection details in environment variables.
- S3-compatible image storage (MinIO in local development).
- Tests with pytest. Deployment with Docker Compose: services `api`, `worker`, `db` and `frontend`, and a daily database backup.

## 3. Architecture and components

The system is one Python Backend with one separate Worker, one database and one React application. There is no message queue, Redis or general Scheduler.

| Component | Technology | Role |
|---|---|---|
| Backend | FastAPI | API, conversation engine, Business Actions |
| Worker | A separate process, one in the first version | Processing incoming messages (3 to 5 second debounce), sending outgoing messages, scanning timers once a minute, the daily summary and deleting old data |
| Database | PostgreSQL | All state: conversations, messages, inquiries, settings |
| LLM | A replaceable provider through the LLM Provider layer | Message analysis (structured output) and answer wording |
| Knowledge base | Approved text that goes entirely into the model context | pgvector only when the base exceeds about 25,000 characters |
| Frontend | React | Test chat and the secretary interface |
| File storage | S3-compatible, private | Images, signed links |
| Channels | A test channel, and at the end the WhatsApp Cloud API Adapter | Receiving and sending messages |
| Alerts | Email | Urgent handoffs, failures, the daily summary |

**Layers in code.** Each layer talks only to the one below it, and the business logic does not know which channel brought the message.

- **Channel Adapter:** converts a channel message to the internal format and back. The Webhook only verifies the signature, saves, and marks the message for processing.
- **Conversation Service:** locking per conversation, loading context, running the pipeline.
- **Workflow Engine:** a state machine that decides the next step and field.
- **LLM Service:** calls to the model with a schema, logging, cost and prompt version.
- **Business Actions:** creating an inquiry, updating an inquiry, handing off to the secretary. The model requests; the server checks and executes.
- **Outbox:** writing an outgoing message and sending it with retries.

**Asynchronous processing rules.**

- An incoming message is saved with `processing_status = pending`. The Worker picks conversations whose last message is older than 3 to 5 seconds, under a lock (`FOR UPDATE SKIP LOCKED` or a per-conversation lock), and processes all the pending messages together.
- A message stuck in `processing` for more than 5 minutes returns to `pending`. After 3 failures it is marked `failed`, the conversation passes to the secretary and an alert is sent. Until stage 6 the alert goes to the system administrator only and no inquiry is created; the conversation appears in the waiting list.
- An outgoing message is written to `Messages` as `queued` in the same transaction that updates the conversation state, and the Worker sends it with backoff. After the attempts are exhausted: `failed`, an alert, and the message is shown to the secretary as "not sent".
- When processing a message, the Worker checks whether a new customer message or a secretary message arrived while the model was thinking. A secretary message wins: the bot's answer is cancelled and the conversation moves to human handling.

## 4. Data model

Four central tables hold all the logic: customers, conversations, messages and inquiries. The rest support them. Timestamps are stored in UTC and displayed in Israel time.

| Table | Main fields | Note |
|---|---|---|
| Customers | id, phone_e164 (nullable), external_id, external_channel, profile_name, display_name, is_blocked | At least one of `phone_e164` or `external_id` (CHECK constraint). The approved name is separate from the profile name |
| Conversations | id, customer_id, status (active, closed), version, human_handling, last_handoff_ack_at, last_after_hours_check_at, last_customer_message_at, awaiting_human, summary, current_flow, step, collected_data (JSONB), missing_fields, clarification_attempts, current_inquiry_id, pending_handoff_inquiry_id | The entire conversation state is here. A new conversation starts after 7 days of inactivity |
| Messages | id, conversation_id, direction, sender_role (customer, bot, secretary, system), type, text, attachment_id, external_message_id (unique), processing_status, processing_started_at, delivery_status, attempts, next_attempt_at, sent_by_user_id, metadata (JSONB), created_at | All messages are always saved, even when the bot is off |
| Inquiries | id, customer_id, conversation_id, type, status, priority (normal, urgent), details (JSONB), summary, customer_visible_status, source, handoff_reason, missing_fields, is_complete, partial_reason, updated_after_creation, acknowledged_update_at, contact_for, is_sensitive, created_at, closed_at | `details` is validated by a schema per type |
| InquiryNotes | id, inquiry_id, user_id, text, created_at | The secretary's internal notes |
| Attachments | id, message_id, inquiry_id, storage_key, mime_type, size_bytes, deleted_at | The file is in private storage |
| KnowledgeDocuments | id, title, content, category, status (draft, published), valid_from, valid_until, updated_by, updated_at | No version history |
| MessageTemplates | id, key, text, is_active, updated_by, updated_at | One wording per key (feminine) |
| Users | id, name, email, role (secretary, owner), is_active, plus the authentication library's fields | Added by script |
| WorkHours | id, weekday, start_time, end_time | The secretary's work hours. Bot hours are the complement |
| ScheduleExceptions | id, date_from, date_to, time_from (nullable), time_to (nullable), mode (closed, secretary_off), note, created_by | Manual exceptions: holidays, vacation, Shabbat |
| BotSettings | key, value (JSONB), updated_by, updated_at | Manual switch, timers, caps, `last_summary_date`, `alert_email`, `admin_email`, `daily_summary_time` (defaults in `app.toml`) |
| Notifications | id, kind (urgent_inquiry, daily_summary, failure), inquiry_id, key, status (queued, sent, failed), attempts, next_attempt_at, sent_at, error, created_at | Email alerts, written in the transaction that causes them and sent by the Worker with retries, like the Outbox. The content is built at sending time, so no customer data is stored here. One daily summary per date (unique `key`) |
| LLMCallLog | id, conversation_id, purpose, model, prompt_name, prompt_version, tokens_in, tokens_out, cost_estimate, latency_ms, status, error, correlation_id | Metadata only, no prompt content |
| BotMistakeReports | id, message_id, inquiry_id, reported_by, category, comment, created_at | The "the bot was wrong" button |
| InboundEvents | id, external_event_id, payload_enc, signature_valid, status, received_at | Built in the WhatsApp stage only |
| AuditLog | id, user_id, action, entity_type, entity_id, ip, created_at | Login, file access, blocking, deletion requests |

**Rules.**

- A conversation and an inquiry are separate entities. One conversation can produce several inquiries.
- As long as `current_inquiry_id` is linked to an inquiry, messages update it and do not create a new one. Inquiry creation is idempotent: a retry after a crash checks whether an inquiry was already created.
- Creating an inquiry, updating the conversation state and writing the outgoing message happen in the same transaction.
- Indexes: `Messages.external_message_id` unique; `Messages (processing_status, created_at)`; `Messages (conversation_id, created_at)`; `Inquiries (status, priority, created_at)`; `Customers.phone_e164`.
- Soft delete on business entities, and physical deletion according to the security and privacy section.

## 5. Message processing pipeline

Every incoming message goes through the same ten steps, and the server decides at each step. The model is called only twice, for analysis and for wording.

1. **Receive and save.** The channel converts the message to the internal format and it is saved in `Messages` by `external_message_id`. A message that was already saved is not processed again.
2. **Pre-checks.** A blocked customer, a rate-limit breach (30 messages per hour, 150 per day), a bot that is off, or a conversation in human handling: the message is saved and marked as waiting, without processing.
3. **Debounce.** The Worker processes a conversation only 3 to 5 seconds after its last message, and merges consecutive messages.
4. **Lock per conversation,** so that two messages of the same conversation are never processed in parallel.
5. **Load context.** The conversation state, the latest messages, a previous summary and the customer's open inquiries.
6. **Analysis (LLM, structured output).** Intent, extracted details, corrections, a request for a representative, urgency, sensitivity. The output is validated by a schema; invalid output gets one retry and then a handoff.
7. **Update the Workflow.** The server updates `collected_data`, computes missing fields and decides the next action: ask, create an inquiry, update it, or hand off.
8. **Wording (LLM).** An answer according to the state, the missing field and the knowledge base information.
9. **Answer checks** (see section 9). On a violation: rephrase once, then hand off to the secretary.
10. **Check before writing.** If a new customer message arrived while wording, return to step 5 (up to twice). If a secretary message was written, the answer is cancelled and the conversation moves to human handling. Otherwise: write to the Outbox and update the state in the same transaction.

Every call to the model is recorded in `LLMCallLog` with the prompt version and the model.

**Failure handling.**

| Failure | Handling |
|---|---|
| The model is unavailable or timed out | One retry, then a message to the customer (`llm_failure`) and a handoff to the secretary with a failure marker |
| Invalid structured output | One retry, then a handoff |
| Answer checks failed twice | Handoff with the reason `validation_failed` |
| Database error on write | The message stays `pending` and is processed again, with nothing sent to the customer |
| Sending failed | Retries with backoff, then `failed`, a "not sent" message for the secretary and an alert |

## 6. Conversation flows and inquiries

Three collection flows, questions from the knowledge base, and complaints. Everything else becomes an inquiry to the secretary. The "asked" marker means the bot asks about the field but the inquiry is not blocked without it: after one repeated question it continues, and the field is recorded as missing.

| Flow | Fields (asked) | Notes |
|---|---|---|
| Buying a wig (`purchase`) | Name if missing, color, length (*hair type removed 2026-12-30 at the developer's request: the business works with natural hair only*) | A model or image and additional preferences are captured if provided, and not asked |
| Upgrade or recolor (`upgrade`) | Name if missing, upgrade type, wig details, description of the request | A preferred time is captured if provided. *Changed 2026-12-30 at the developer's request: the fields are not asked one by one. The bot asks once, in general, for what she needs and any detail about her wig (with her name if needed), records what she then writes, and lists the rest as missing (`general_ask_flows` in `app.toml`)* |
| Styling (`styling`) | Name if missing, service type, requested time | The secretary coordinates the appointment. *Asked once, in general, like an upgrade (changed 2026-12-30)* |
| General or price question | No fields | Answered from the approved knowledge base. No answer in the base: a `general_question` inquiry with no details |
| Complaint (`complaint`) | What happened, when, order if any, images | Immediate handoff, priority `urgent`, email alert |
| Refund and warranty (`refund_warranty`) | Order details, description of the problem, images | The bot neither approves nor denies. It shows a policy only if it is verbatim in the knowledge base |
| Order status, appointment change or cancellation, request for a representative, unclear message | None | An inquiry to the secretary with a summary, without a promise. Status: the bot gives only the `customer_visible_status` the secretary approved |

**Price question:** the bot does not give a number unless it is in the knowledge base. The model words this in its own words: the price depends on the wig and the request, so the secretary will get back to her with an exact quote; when she presses, it says so again in other words. The fixed fallback wording (`price_response`, and `price_pressure` for a press): "המחיר תלוי בפרטי הפאה והבקשה, ולכן המזכירה תחזור אליך עם הצעה מדויקת." (The price depends on the wig details and the request, so the secretary will get back to you with an exact quote.) Pressing twice triggers a handoff: the first question gets the price answer, a first press gets it again in other words, and a second press hands off (`price_presses` in `app.toml`).

**Conversation rules.**

- One question at a time, two related ones at most. Several details in one message are all captured.
- Correcting a detail updates it without asking again about the rest.
- The customer's name is asked once, in the first inquiry, if there is no approved name and no WhatsApp profile name. *Changed 2026-12-30 at the developer's request: a profile name is enough not to ask.* The WhatsApp profile name is still not considered approved: it is not stored as her name.
- After two to three misunderstandings at the same step, hand off to the secretary.
- When all asked fields have been collected, the inquiry is created immediately. The bot tells the customer what was recorded and that she can correct it, in one or two natural sentences worded by the model from the recorded fields only (the fixed list in `summary_created` is the fallback). A late correction updates the inquiry and sets `updated_after_creation`.
- A person who says she is buying a gift or is writing on someone else's behalf: `contact_for` is stored on the inquiry, and the customer's name is not overwritten.

**Update or new inquiry** (in order, the first that applies):

1. `current_inquiry_id` is set and the message continues the same topic: update.
2. A correction, cancellation or status question: update or reference the relevant inquiry.
3. An open inquiry of the same type created in the last 14 days exists and the details complete it: the bot asks whether it is the same request. Yes: update. No: a new inquiry.
4. Otherwise: a new inquiry.

A message that updates an inquiry in progress (`in_progress`) does not change its status. It marks `updated_after_creation` so the secretary sees the content changed.

**Topic switch and partial inquiry.**

- Switching from topic to topic in the middle of collection: a partial inquiry of the previous topic is created immediately (`is_complete = false`, `partial_reason = topic_switch`) if at least one detail was collected in it, and the state is reset to the new flow. Returning to the topic updates the same inquiry without asking.
- A general question, a price question or a status question in the middle of collection is not a topic switch: the bot answers and continues.
- Collection interrupted for more than 4 hours: a partial inquiry is created (`partial_reason = idle_timeout`) and the state stays active.
- An additional request of the same type (for example another wig) that the customer confirms is separate: the current inquiry is closed as it is and a new one is opened.

**Inquiry statuses:** `new`, `in_progress`, `waiting_customer`, `done`, `cancelled_by_customer`, `closed_no_response`. The secretary moves between them, except `new`, which the system sets, and `cancelled_by_customer`, which the bot sets when the customer cancels. A closed inquiry can be reopened, and a new customer message about a handled inquiry reopens it.

**Language:** Hebrew. English: a basic answer. Any other language: handoff to the secretary. The address form is feminine, and in answers the model phrases, the prompt instructions switch to neutral wording when the person is a man or a gift buyer.

## 7. Bot hours and leaving a conversation

**When the bot is active.** The bot is active when the secretary is unavailable: outside the weekly `WorkHours`, on exception days marked in `ScheduleExceptions`, or when the manual switch "the secretary is not available today" is on. There is no Hebrew-calendar library: Shabbat and holidays are entered manually as exceptions (a day or a date range, type `closed` or `secretary_off`, and hours if the exception is partial).

| State | Behavior |
|---|---|
| The secretary is available (within work hours, no exception) | The bot does not process and does not answer. The message is saved and appears in the waiting conversations list. If the secretary has not answered by the time the bot becomes active, the "unanswered message" rule below applies |
| The bot is active (outside hours, a `secretary_off` exception, or the manual switch) | The bot answers according to the flows |
| A closed day (`closed`: Shabbat, a holiday) | Full silence: no outgoing messages. Messages are saved and handled at the end of the closure, and the maximum message age check (24 hours) is measured from the end of the closure (open decision 2) |

The check is a single function, `is_bot_active(now)`, which is the only source of truth. Everything that needs to know whether the bot is active (the processing pipeline, the check before sending, the secretary interface) calls it, and there is no hours logic anywhere else.

**Unanswered message (`after_hours_check`).** A message received while the secretary was available or on a closed day, and not answered (no secretary message after it and `human_handling` off), is handled this way the moment the bot becomes active:

- More than 24 hours passed: the "message too old" rule below applies.
- Otherwise, before any analysis, the bot sends one message from the `after_hours_check` template: it introduces itself as an automatic assistant and asks whether the customer already received an answer. The wording is in open decision 10. The send is recorded in `last_after_hours_check_at`, so it is not sent again in the same period.
- The customer's reply is processed as usual, together with the saved original message. The analysis schema includes an intent `already_answered`: the bot thanks the customer, creates no inquiry, and the conversation stays open. Any other content continues in the regular flow.
- The same rule applies at the end of a closed day, if the bot is active at that time.

**Manual control.** The "the secretary is not available today" switch works until the end of the local day and then turns off. The business owner or the secretary can add exceptions in advance on the settings screen.

**Human handling (`human_handling`).** The flag has two phases:

- **Handed off by the bot, not yet taken over** (`pending_handoff_inquiry_id` is set). The bot handed the inquiry to the secretary and she has not written or pressed "I'm handling it" yet. The bot keeps the customer company so she is not met with silence: it answers questions from the knowledge base as usual, and anything else she writes (more of the complaint, a request for a representative, a new request) is added to the handed-off inquiry, which is marked `updated_after_creation`, with no new inquiry, no new alert and no new collection. The reply to such a message is worded by the model (polite, short: it is an automatic assistant, what she wrote was added for the secretary) and goes through the answer checks; if it fails them twice, the `handled_ack` template is sent instead, with no further handoff.
- **Taken over by the secretary** (she wrote to the customer or pressed "I'm handling it"; `pending_handoff_inquiry_id` is cleared). The bot does not phrase or send anything in this conversation, except `handled_ack`.

A handoff after a repeated processing failure has no inquiry, so it goes straight to the second phase.

It turns on when:

- The secretary wrote to the customer (an echo message, or a message from the interface).
- The secretary pressed "I'm handling it".
- The bot handed the conversation to her (a complaint, a repeated failure, a request for a representative).

It turns off when:

- The secretary pressed "return to bot".
- 7 days passed without a message in the conversation.
- The secretary turned `human_handling` off manually on the conversation card.

In the first build stage the first two ways of turning it off are enough, and the rest are added in stage 5.

**The `handled_ack` message.** When the bot is active and the customer writes in a conversation the secretary has taken over, the bot sends exactly one message ("הפנייה שלך אצל המזכירה והיא תחזור אליך בשעות הפעילות", meaning "Your inquiry is with the secretary and she will get back to you during working hours") and does not repeat it in the same bot-active period. It is not sent when the secretary already answered after the customer's messages. After that the messages are only saved and appear in the waiting conversations list. Until stage 5 brings bot-active periods, it is sent once per takeover, and "return to bot" resets it.

**When the bot does not answer even though it is active:**

- The secretary took the conversation over (except `handled_ack`).
- A secretary message arrived while the bot was thinking. The bot's answer is cancelled (`cancelled`) and the conversation moves to human handling.
- A closed day.
- The message is too old: if more than 24 hours passed since it was received (or since the end of the closure), the bot does not answer. An `out_of_scope` inquiry is created for the secretary with the messages verbatim, without model analysis.

## 8. Handoff to the secretary and alerts

Handoff to the secretary is a regular outcome of a conversation, not a failure. Every handoff creates or updates an inquiry, turns on `human_handling` when needed, and sends an alert. Until the secretary takes the conversation over, further messages update the same inquiry (section 7).

| Handoff reason (`handoff_reason`) | Priority | Immediate alert |
|---|---|---|
| `complaint`, `refund_warranty` | urgent | Yes |
| `human_requested` (the customer asked for a representative) | urgent | Yes |
| `validation_failed`, `llm_failed`, `unclear_x3` | urgent | Yes |
| `order_status`, `appointment_change`, `out_of_scope` | normal | No, included in the list and the daily summary |
| `price_pressure` (she pressed for a price that is not in the knowledge base; the first question's `price_question` inquiry is updated) | normal | No, included in the list and the daily summary |
| A completed collection (`purchase`, `upgrade`, `styling`) | normal | No, included in the list and the daily summary |

**What is sent to the customer.** One handoff message: what was recorded, that the secretary will get back to her, and during closed hours roughly when. The bot does not promise an exact time and does not promise an outcome.

**Model wording with fixed fallbacks.** So that the bot does not sound like a form, the moments the server decides (a handoff, a recorded request, a price that is not in the base, a reply after a handoff) are worded by the model in its own words, from the facts the server gives it, and go through the answer checks like any free-form answer. If the wording is empty, fails the checks twice or the model does not respond, the fixed template for that moment is sent instead, with no further handoff. What must be said is set in the prompt instructions, not in fixed sentences. Messages that must be exact stay fixed templates: the opening message (that she is talking with a bot; *changed 2026-12-29 at the developer's request: the wording is "היי, כאן העוזרת הדיגיטלית של [שם העסק] ❤️" and no longer says that the conversation is saved, to be checked in the legal review of decision 8*), the model-failure message, and confirmations such as a cancellation or "is it the same request?". The cost: one more model call for a handoff and for a recorded request.

**What the secretary receives.** In every inquiry: a short bot summary (2 to 4 lines), the collected and missing fields, the handoff reason, the priority, and images if sent. The summary is built from the structured fields and not from free model text, so that no detail can be invented in it. *Changed 2026-12-30 at the developer's request: the model also writes its own summary of the conversation for the secretary (`inquiry_summary` prompt), so that what she asked later, such as whether her wig is ready, is not lost. The Worker writes it a few seconds after the inquiry is created or changes; it is shown in place of the structured summary, which stays as the fallback when the model fails and is what the urgent email holds. The collected fields are still shown beside it. An inquiry for a message too old to answer gets no model summary.*

**Alerts.**

- An immediate email alert for an inquiry with priority `urgent`, with a direct link to the inquiry in the interface. It holds the name, the subject and what the bot recorded in the inquiry (the structured fields, as in the inquiry summary), and nothing else from the conversation. *(Changed 2026-12-28 at the developer's request; it used to be the name and the subject only.)*
- A daily summary email, once a day at a time set in `BotSettings`, with all new inquiries, partial inquiries and conversations waiting for an answer. Its sending is recorded in `last_summary_date`, so a server restart does not send it twice. When there is nothing to report, a short email says so. Until stage 5 it is sent every day, including Shabbat; from stage 5 on working days only.
- A failure alert to the system administrator: a message that failed 3 attempts, a failed send, or an LLM provider that does not respond. At most one alert for the same failure per hour.
- There are no SLA timers, no automatic "we received your message" and no automatic escalation. The "waiting conversations" list in the interface is sorted by how long the customer has been waiting.

The inquiry summary is not a substitute for reading the conversation. Every inquiry links to the full conversation in the interface, and the secretary can add an internal note that the customer does not see.

## 9. Knowledge base and answer checks

**The knowledge base.** About 30 records in `KnowledgeDocuments`, each written or approved by the business owner: frequently asked questions, the ordering process, delivery times, shipping, care and maintenance, address and hours. Each record has a title, short content, a category and an `approved` marker. Only approved records enter the model context.

- The whole base is loaded into the model context on every call, as long as it is smaller than about 25,000 characters. There is no vector search and no indexing.
- If the base grows beyond that, add a simple retrieval by category, and only then pgvector.
- Prices appear in the base only if the business owner approved them explicitly. The default is that there is no price.
- A question with no answer in the base gets "I'll check and get back to you" and becomes a `general_question` inquiry. The bot does not complete information from the model's general knowledge.

**Checks on the bot's answer** (in code, before writing to the Outbox). The checks run on the text the model phrased, including the worded handoff, summary and price messages. Fixed templates are not checked.

| Check | Blocks |
|---|---|
| Numbers and currency | An amount, a discount percentage or a price that does not appear in an approved record |
| Dates and times | A date, day or hour that was not taken from the settings or the base (for example a delivery time that was not approved) |
| Contact details and links | A phone number, address, email or link that is not on the allowed list |
| Other phone numbers | A number belonging to another customer, or any number that does not belong to the conversation |
| Promises | Wording such as "will be shipped tomorrow", "will be ready by", "guaranteed", "we will refund" |
| Length and language | An answer longer than 600 characters, or in a language other than the customer's |

When a check fails, the bot rephrases once, with an explicit instruction about what is forbidden. If the second wording also fails, the conversation passes to the secretary with `handoff_reason = validation_failed`, and the blocked answer is kept in `LLMCallLog` for review.

**Protection from instructions inside a customer message.** The message content is passed to the model as data only, inside a marked tag. The system instructions are kept separately. The checks above apply even if the model agreed to a customer's request (for example "say the price is 100").

**Reporting a mistake.** The secretary has a "the bot was wrong" button next to every bot message. It saves a record in `BotMistakeReports` with the message, the conversation context, the prompt version and the model. There is no follow-up process: the business owner goes over the list and fixes the knowledge base or the prompt.

**Prompts.** Text files in code, under regular version control. Every record in `LLMCallLog` stores the prompt name and the file's hash, so it is possible to know which version answered.

## 10. Minimal secretary interface

One React application, in Hebrew and right-to-left, that also works on a phone. Five screens and settings, with no dashboard, no expanded customer card, and internal notes only at the inquiry level.

| Screen | Contents |
|---|---|
| Inquiry list | Filtering by status and priority, search by name or phone, and urgent inquiries at the top of the list |
| Inquiry details | The collected and missing fields, the bot summary, images, status change, internal notes, and a link to the conversation |
| Conversation | The messages in order, a distinction between customer, bot and secretary, the "I'm handling it" and "return to bot" buttons, and the "the bot was wrong" button |
| Waiting conversations | Conversations in human handling, and messages that arrived while the secretary was available, in which the customer wrote and has not yet been answered, from the oldest to the newest |
| Settings | Work hours, exceptions (a day or a range, `closed` or `secretary_off`), the "the secretary is not available today" switch, the daily summary time, the alert email, and the knowledge base |

**No replies from inside the system.** The secretary answers customers from her own WhatsApp application. The system sees the message through an echo event and turns on `human_handling`. If a dedicated number is chosen instead of Coexistence (open decision 1), a compose box is added to the conversation, and that adds about a week of work.

**Permissions.** Two roles: `owner` (the business owner or the system administrator) and `secretary`. Only `owner` sees settings, the knowledge base and the cost report. There are no other roles.

**API.** A narrow set of endpoints: inquiry list, inquiry details, status change and note, a conversation and its messages, turning `human_handling` on and off, reporting a bot mistake, and settings control. Lists and conversations are loaded with pagination.

**Real-time updates.** Not required in the first version. Lists refresh every 30 seconds or on a click, and the real alert is the email.

## 11. Security and privacy

A basic and binding level, without the requirements of a large product.

**Authentication and access**

- Login with a password through a well-known authentication library. No hand-written authentication. Passwords are stored only as a hash.
- MFA is mandatory only for the `owner` role. It is optional for the secretary.
- A session expires after a fixed number of days, and requests are rate-limited for login and for sensitive API endpoints.
- HTTPS everywhere, and secure defaults for storage and server settings.

**Secrets and data**

- Keys (LLM, WhatsApp, email, database) are in environment variables only, not in code and not in logs. The `.env` file does not go into git.
- Messages and customer details are not written to the general logs. `LLMCallLog` keeps metadata only (model, prompt version, time, cost, result, and not content).
- The database and image storage are private, with encryption at rest. Images are reachable only through a signed address that expires after a short time.
- Sending images to the model is off in the first version. Images are saved and shown to the secretary only.
- There is no malware scanning. Only file type and size are limited (JPEG, PNG, WebP, up to 5MB per image).

**Backup and changes.** A daily automatic database backup with 14-day retention, and a restore tested once before the pilot. There are no formal RPO and RTO targets. The only environment with a deployment mechanism is production, plus one small Staging environment for the test chat.

**Retention and deletion.** One rule: messages and images are kept up to 12 months from the last activity in a conversation, and then deleted by a daily Worker task. The inquiries themselves and the contact details are reduced or removed in the same framework. When a customer asks for deletion, the secretary assists manually, using an administration command that removes the customer's conversations and messages. The final retention periods are an open decision for legal review.

**Log of important actions.** `AuditLog` records only sensitive actions: a failed login, a change of permissions or password, export or deletion of customer data, and one settings change (turning the bot on or off, changing hours). Not every settings change is recorded.

**System health.** A `/health` endpoint that checks the database and whether the Worker updated in the last minute, a free external monitoring service watching it, and errors going to a structured log with a request id and without message content.

## 12. Build order

An order intended to lead to a working system in the test chat in the middle of the project, and only then to connect it to WhatsApp. Every stage ends with something that can be run and tested.

| Stage | What to build | Done when |
|---|---|---|
| 1. Project skeleton | Code structure, migrations for all tables, login, roles, `/health`, config files | The server starts, migrations run from scratch, login works |
| 2. Basic answer in the test chat | Test-chat Channel Adapter, message storage, the full pipeline with the LLM provider and the knowledge base, answer checks, Outbox | A question with a price in the base is answered; a question with a price that is not in the base is handed to the secretary |
| 3. Collection flows and inquiries | The three collection flows, inquiry creation, partial inquiry, topic switch | A complete conversation is collected into one inquiry; a break in the middle creates a partial inquiry after 4 hours |
| 4. Handoff and alerts | Complaints and refunds, `human_handling`, emails, the daily summary | A complaint that came in goes out immediately with an alert; after the handoff the bot answers questions and adds the rest to the same inquiry; the bot stayed silent once the secretary took over |
| 5. Secretary interface and bot hours | The five screens, `WorkHours`, exceptions and the manual switch; collecting messages during closed hours | The secretary returns a conversation to the bot; the bot stayed silent on a Shabbat entered as an exception |
| 6. Resilience and security | Provider and send failures, daily deletion, backup, handling a message that arrived twice and linking it to the right conversation | A server restart does not lose a message and does not send one twice |
| 7. WhatsApp connection and pilot | WhatsApp Cloud API Adapter, Webhook signature verification, `InboundEvents`, the echo message, the 24-hour window, internal pilot | One real conversation from the first message to the inquiry, and a secretary message turns the bot off |

> Numbering note: specification 3.1 calls the WhatsApp stage "stage 6" (its stages 5b and 6 correspond to this document's stage 7). In this build order, WhatsApp is stage 7.

**Tests.** In every stage write automated tests only for logic where there is a real risk of error (answer checks, hours and exceptions, message processing, secretary priority, the difference between an open and a new inquiry). What the model actually answers is not a unit test, so a fixed set of about 30 real conversations from the past is run in the test chat before the pilot, and the secretary reviews them.

**Hours in the test chat.** The chat reads the clock from the server, but allows setting a mock time to test bot hours, exceptions and Shabbat. Without it the most complicated part cannot be tested.

**The last rule.** Connect to WhatsApp only after stages 1 to 6 work in the chat. A problem in the connection should be a channel problem, not a logic problem. It is recommended to start the number-eligibility check with Meta (decision 1) in parallel with stages 1 to 3, because it does not depend on code.

## 13. Outside the first version, and open decisions

**Outside the first version.** All of these are described in specification 3.1 and can be brought back when there is a real need.

- Calendar connection and appointment booking, and WhatsApp Flows. Reply buttons and lists can be added at the connection stage.
- Additional flows: order status from an order system, appointment change and cancellation.
- An automatic Hebrew calendar for Shabbat and holidays, an automatic "we are closed" message, and separate feminine and masculine templates.
- Voice messages and transcription, images through Vision, reminders and proactive messages, merging inquiries and customers, duplicate detection.
- Automatic SLA, a general Jobs system and Scheduler, a separate Guardrail, advanced RAG, analytics reports, prompt version management.
- Load tests, WCAG, MFA for all users, multiple environments and full CI/CD.

**Open decisions.** These are questions that have not yet been decided. In most cases it is possible to start building before they are answered.

| # | Decision | Default in the build | Who decides and when |
|---|---|---|---|
| 1 | WhatsApp number: Coexistence with the existing number, or a dedicated number (decision 4 in the spec) | The code structure stays the same in both options; only the secretary interface changes | The business owner and the secretary, after checking with Meta, before stage 7 |
| 2 | Whether the secretary requires an automatic "we are closed" message on Shabbat (decision 18 in the spec) | Full silence | The business owner, before stage 5 |
| 3 | Which model and provider to use, and the monthly cost cap | **Decided 2026-12-20:** OpenAI, GPT-4.1-mini as the starting point, set in a config file. Cap of 10 USD a month during development, enforced by the server (not only an alert) | The developer |
| 4 | What goes into the knowledge base and what may be said about prices (approval of the final wording) | **Interim, 2026-12-20:** dummy records in `knowledge_base/`, blocked in production, until the business owner approves real content. The bot never makes up a price or commits to one that was not approved | The business owner, before the pilot |
| 5 | Whether the secretary needs replies from inside the system | No, she answers from the WhatsApp application | The secretary, when connecting the number |
| 6 | The secretary's regular work hours and exceptions | Enter them in the interface in stage 5 | The secretary |
| 7 | The refund and warranty policy the bot is allowed to quote | The bot does not show a policy, it only hands off | The business owner, after stage 4 |
| 8 | Retention periods: whether 12 months is the right setting, and the legal wording of the privacy policy | 12 months, with a note for legal review. Also check whether the opening message must say that the conversation is saved (removed 2026-12-29 at the developer's request, section 8) | The business owner, before the pilot |
| 9 | Whether the pilot requires a baseline measurement (how many inquiries the secretary handles now) | A manual report of one week before activation | The business owner |
| 10 | The wording of the `after_hours_check` message and the business name that appears in it | **Set 2026-12-29:** business name "חני קניג"; the message opens "היי, כאן העוזרת הדיגיטלית של [שם העסק] ❤️" and goes on as before. Earlier default: "שלום, כאן העוזר האוטומטי של [שם העסק]. ראיתי שכתבת מוקדם יותר. האם קיבלת מענה? אם לא, אשמח לעזור או להעביר את הבקשה למזכירה." (Hello, this is the automatic assistant of [business name]. I saw that you wrote earlier. Did you get an answer? If not, I will be happy to help or pass your request to the secretary.) | The business owner and the secretary, before stage 5 |

**What to do now.** Stage 1 can be started today. Of the decisions, the most urgent are 1 (because Meta's approval involves waiting time) and 3 (because it determines the LLM provider code). The others are needed from stage 2 onward.
