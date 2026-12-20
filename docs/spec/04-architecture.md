## 4. Architecture

### 4.1 Components

| Component | Technology | Responsibility |
|---|---|---|
| Backend | Python + FastAPI | API, conversation engine, Workflows, integrations |
| Frontend | React | Test chat interface and secretary UI |
| LLM | Model provider swappable through an LLM Provider layer (chosen in decision 10) | Understanding messages, extracting details, phrasing answers |
| Database | PostgreSQL | Business data, conversations, conversation state, outgoing messages and timers |
| Knowledge base | Direct context; when the base grows, pgvector for simple retrieval (section 11) | Approved information for answers |
| Worker | A process separate from the API, one process at launch | Processing messages (Debounce), sending outgoing messages, timers and the daily summary (section 4.3) |
| File storage | S3-compatible, private | Images and media, signed links |
| Channels | Test channel; WhatsApp Cloud API Adapter (stage 6) | Receiving and sending messages |
| Notifications | Email | Urgent handoffs, faults, daily summary |
| Calendar | API of the existing calendar (second version) | Availability, appointments |

**Note.** FastAPI Background Tasks are **not** used to process messages, because they are lost on restart and violate principle 2.

**System independence.** Our server decides the inquiry state, the required fields, the allowed actions and the move between process steps. The model understands the customer and phrases answers; it is not a free Agent that decides by itself what to do. Meta Business Agent Platform is not used as the system's engine. This keeps the system predictable, testable and easy to extend.

### 4.2 Code layers

1. **Channel Adapters:** convert a message from a channel into a uniform internal format and back. One interface: receive a message, send a message, download media. For WhatsApp this is the WhatsApp Cloud API Adapter (section 21); the Webhook itself only verifies, stores and marks the message for processing, and contains no conversational logic.
2. **Conversation Service:** receives a uniform message, manages locking, storage and runs the pipeline.
3. **Workflow Engine:** a state machine; decides the next step.
4. **LLM Service:** a wrapper for model calls, with schemas, error handling, logging, cost and prompt version.
5. **Knowledge Service:** loading the knowledge base into context, and later simple retrieval (section 11).
6. **Business checks on answers:** functions in code that check an answer before sending (section 12.2).
7. **Business Actions (Tools):** create an inquiry, update inquiry details, hand off to the secretary and inquiry status. Actions are predefined and accept validated parameters only. The model requests an action and the server checks whether it is allowed and executes it. The model does not write to the calendar directly and does not change an inquiry's status by itself. In the second version, calendar availability check, appointment creation, cancellation and change are added (section 22.1).
8. **Worker:** processing incoming messages, sending outgoing messages and checking timers (section 4.3).
9. **Outbox Service:** writing outgoing messages and sending them, and tracking send failures (section 4.4). At launch these are bot messages; secretary messages from inside the system only if a dedicated number is chosen (section 18.5).
10. **Notification Service:** immediate email alerts to staff.
11. **Data Access:** DB access.
12. **Integrations layer:** every external service is reached only through a uniform interface, so a provider or service can be replaced without changing business logic: WhatsApp Adapter (communication with WhatsApp Cloud API), LLM Provider (model providers), Email Adapter (summaries and alerts), Storage Adapter (images and files). In the second version a Calendar Adapter is added.

### 4.3 Async processing and timers

Async processing relies on the Database and one Worker, with no Jobs table and no general Scheduler. Two things must be reliable: processing an incoming message and sending an outgoing message. The other timers are simple time checks.

| What | How |
|---|---|
| Processing an incoming message (Debounce) | An incoming message is stored in Messages with processing_status = pending. The Worker selects conversations that have pending messages whose latest message is older than 3 to 5 seconds, and processes them together. |
| Reliable sending | Outbox (section 4.4): an outgoing message is written as queued, and the Worker sends it and retries with Backoff. |
| Timers | Checked in a periodic scan (once a minute) based on time fields in the DB: interrupted collection (4 hours), end of human handling and closing a conversation (7 days of inactivity), and bot activation (transition from off to on). There is no separate task per timer. |
| Daily summary | The scan checks whether the summary time has arrived and whether it has not yet been sent today (BotSettings.last_summary_date), and updates the date in the same atomic operation. |
| Data cleanup | Once a day the scan runs data deletion according to the retention policy (section 23.4). |

**Rules:**

- Safe claiming: FOR UPDATE SKIP LOCKED or a per-conversation lock, so two messages of the same conversation are not processed in parallel, and several Workers can run.
- Restart: a message in processing state whose processing start time (processing_started_at) is older than 5 minutes returns to pending, so it is not lost.
- Retries: a processing failure increments the attempt counter. After 3 attempts the message is marked failed, the conversation is handed to the secretary (technical_failure) and an alert is sent.
- Timer checks are idempotent: each timer relies on a state in a table (for example, there is no open partial inquiry for the conversation), so a double run does no harm.
- Media download happens in the processing step and not in the Webhook.
- If load requires a general queue or Redis in the future, it can be added. The capacity plan in section 4.6 does not require it.

### 4.4 Outbox for outgoing messages

Every outgoing message (bot or system) is first written as a record in Messages with **delivery_status** = queued, in the same transaction in which the conversation state was updated. The Worker sends it through the channel and updates the status: queued, sending, sent, failed, cancelled. A send failure causes a retry with Backoff (fields attempts and next_attempt_at), and after exhaustion: marking failed, an inquiry to the secretary and an alert. This way no message is sent without a record, and no record exists for a message that was not sent. The external message id (for example wamid on WhatsApp) is stored from the channel's response, to match a late failure event. Delivery and read statuses (delivered, read) are not stored and not shown to the secretary (section 18.1); a send failure is shown to the secretary as an unsent message, with an option to retry. Before sending a bot message the Worker checks that the conversation is not in human handling (human_handling) and that no secretary message was received in it after the message was created. If the condition is not met, the bot message is marked cancelled, is not sent, and the event is logged (section 5.1).

### 4.5 Environments and CI/CD

| Environment | Purpose | Data |
|---|---|---|
| Dev | Local development, mock model by default | Dummy data |
| Staging | A small deployment for the internal pilot and a test WhatsApp number. Can be shut down after launch | Dummy data only, no real customer data |
| Prod | Production | Real data |

- Basic pipeline: unit tests and integration tests with a mock model, Lint, Image build and deployment. Deployment to Prod needs manual approval.
- Versioned DB migrations (Alembic) that run before the version is activated.
- Secrets in a Secret Manager or secure environment variables, not in code. Per-environment settings in environment variables.
- Feature switches in settings (BotSettings): WhatsApp channel, allow-list for the limited launch and disabling a flow. Debug switches and test routes are not loaded in Prod at the code level (section 20).

### 4.6 Non-functional requirements

| Topic | Requirement [proposed] |
|---|---|
| Availability | 99.5% per month |
| Response time | From the end of Debounce to writing the answer to the Outbox: P95 up to 12 seconds, P99 up to 25 seconds. Secretary UI: P95 up to 500ms for lists |
| Capacity | Planned for 1,000 messages per day and 50 concurrent active conversations, with horizontal scaling of Workers |
| RPO / RTO | RPO up to 15 minutes (continuous backup, PITR); RTO up to 4 hours |
| Backups | Automatic daily backup with point-in-time recovery, 30-day retention, and a restore test before launch and every six months |
| Resilience | A server or Worker restart does not cause a lost message, a duplicate send or a lost timer |
| Accessibility | Israeli accessibility standard (WCAG 2.1 AA) in the secretary UI, including full RTL |
| Browser compatibility | Chrome, Safari, Edge, Firefox latest versions; mobile iOS and Android |
| Monitoring | Section 24 |
| Localization | Hebrew and RTL; a structure that supports additional languages |

> Note for the build: the separate build document (`docs/BUILD.md`) deliberately lowers several of these requirements for the first version (no formal RPO/RTO, no load tests, no WCAG audit, 14-day backup retention). Where the two differ, `BUILD.md` wins.

### 4.7 Settings management

**Settings management.** The BotSettings table (section 17.1) allows changing settings without deploying a new version. The code reads them from the database (with a short cache) and validates values on write. For each setting the user and time of the last update are stored, and there is no log of every change. Settings include:

- Operating hours, holidays and closure days (section 15).
- Message wording (MessageTemplates, section 16).
- Timer durations and rate limits (sections 7.5, 14.2).
- AI provider and model: replacing it is done in settings, subject to running the test set (section 25).
- Knowledge base parameters (the threshold for moving to retrieval, K, retrieval threshold; section 11).
- Handoff rules to the secretary (reasons and priorities, section 8.1).

At launch no advanced admin UI is needed for every setting: a basic UI for the business owner for what concerns her (hours, exceptions, templates), and the rest by an admin script.
