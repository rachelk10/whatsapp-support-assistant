# System Specification: Customer Service Bot for a Wig Maker (פאנית)

Version 3.1 (English translation of the Hebrew specification) · December 2026 · Development specification.

> Translator's note. The product is used by a Hebrew-speaking wig maker's business. Customer-facing text (templates, example conversations) is Hebrew in the original. This translation keeps the Hebrew message texts as English renderings for readability. The Hebrew originals are the source of truth for exact customer-facing wording. Section numbers match the Hebrew specification, so cross-references such as "section 15.8" work in both.
>
> Terminology: "customer" always means the female customer (לקוחה) unless stated; "secretary" is מזכירה; "business owner" is בעלת העסק; "inquiry" is פנייה (a business record, as opposed to a "conversation", which is the chat); "conversation flow" is מסלול שיחה (not to be confused with "WhatsApp Flows", the Meta feature that is out of scope for the first version).

**Change log for version 3.0 (still applies).**

- Scope reduction: components not needed for a bot that answers customers on WhatsApp, collects inquiries and hands them to the secretary were removed or simplified. Full details of every decision are in section 0.2.
- Calendar integration and WhatsApp Flows moved to a second version (section 22). The first version ends at stage 6.
- Removed: Threads management, a general Jobs and Scheduler infrastructure, a standalone Guardrail service, hybrid RAG, merging and duplicate detection, SLA and smart fallback, voice-message transcription, proactive reminders and messages, and advanced admin and reporting screens.
- Removed sections no longer appear, and numbering was updated accordingly (sections 10 and 14).

## 0. Reading the document

**Conventions.**

- Role names used throughout: **customer**, **secretary**, **business owner**, **system administrator** (a technical role).
- Values marked **[proposed]** are defaults for the business owner to approve, and are configurable in the system (BotSettings).
- The **"asked"** column in the flow tables: the bot asks about the field, but the inquiry is not blocked without it.
- "Outside the secretary's hours" and "during bot hours" mean the same thing. The bot's active hours are the complement of the secretary's working hours (section 15).

### 0.1 Legend: stage markers in headings

- **Section without a marker:** included in the first version, that is, up to the end of stage 6, including the limited launch (section 27).
- **(Stage 6):** depends on the WhatsApp connection.
- **(Second version):** outside the first version. The section describes intent only and will be detailed before development (section 22).
- **A heading without a marker** is an introduction or explanation. The marker does not change content: it sets development priority.

### 0.2 Simplifications decided in version 3.0

The table summarizes what changed compared with version 2.5, and in which sections the change is reflected.

| Topic | What was decided | Sections |
|---|---|---|
| Threads and advanced conversation management | One conversation with a current state (flow, step, collected details) and a message history. No Threads table and no suspended thread. | 7.1, 7.2, 17.1 |
| General Jobs and Scheduler | One Worker for async processing (Debounce) and reliable sending (Outbox). Timers are based on time fields in a periodic scan. No Jobs table and no Scheduler with locking. | 4.1, 4.3 |
| Standalone Guardrail | Approved information only, schema validation and business checks in code before sending. No separate service, events table or False Positive measurement. | 12.2 |
| Advanced hybrid RAG | Direct context. Simple vector retrieval only when the knowledge base grows. | 11 |
| AuditLog for every settings change | Log of important actions only. For settings, only who updated and when is stored. | 4.7, 23.7 |
| Merging customers and inquiries | Removed. | 10, 18 |
| Automatic duplicate detection | Removed. Duplicate prevention happens only inside the current conversation. | 7.2, 10.1 |
| SLA and smart fallback | Immediate email alert, marking of urgent inquiries and a waiting-conversations list. No SLA timers, automatic "we received your message" reply or smart fallback. | 8 |
| Voice-message transcription | Removed. Audio is stored and the bot asks for written text. | 13.4 |
| Prompt and version management | Configuration files and prompts in code. No table and no admin UI. | 25 |
| CI/CD and multiple infrastructures | Basic tests, build and deployment. Dev, light Staging and Prod. | 4.5 |
| Analytics reports | Count of inquiries, statuses and costs. | 18.1 |
| Reminders and proactive messages | Removed, including consent, opt-out and automatic closing of waiting inquiries. | 10, 14 |
| Advanced user management | Basic users and permissions. Users are created by script. | 3, 18.3, 23.1 |
| Privacy and deletion | Clear retention policy and basic scheduled deletion. Access and deletion requests handled by manual procedure. | 23.4, 23.5 |
| Full replay of every AI answer | LLMCallLog with model, prompt version, tokens and cost. Prompt content is not stored. | 13.3 |
| Complex monitoring and reports | Logs, errors and basic alerts. | 24.1 |
| WhatsApp Flows | Second version. Reply buttons and lists remain in stage 6. | 21.4, 22.2 |
| Calendar connection | Second version. | 22.1 |

## 1. Purpose and scope

**Purpose.** Build an AI customer-service bot for a wig maker's business: the bot answers customers on WhatsApp based on an approved knowledge base, collects inquiry details in a structured way and hands them to the secretary in an orderly manner. Above all it makes sure no customer is left without a response during hours when the secretary is unavailable.

**Development approach.** The system is built as a standalone system: our Backend controls business logic, data and processes. First a test chat interface, the Backend, a database and an inquiry-management UI are built. The WhatsApp connection (via Meta's official WhatsApp Cloud API) is an external integration added later through an Adapter and a uniform interface, with no change to the bot logic. Meta services and existing libraries are used when they save development effort, but the system does not depend on an AI engine or Agent platform of Meta, and no MCP.

**In scope for the first version (stages 1 to 6):**

- A conversation engine with intent recognition, detail collection and durable state storage.
- Conversation flows: wig purchase, upgrade or color change, styling (סירוק), order or inquiry status, appointment change and cancellation (as an inquiry to the secretary), complaint and refund, general questions and price questions.
- Answers to questions based on an approved knowledge base (direct context, and simple retrieval when the knowledge base grows).
- A test chat interface, including simulation of the secretary and of the clock.
- An inquiry-management UI for the secretary, an immediate alert for urgent inquiries and a daily summary.
- Operating the bot by fixed hours, exceptions (including Shabbat and holidays) and a manual switch, and a human-handling mode in a conversation the secretary has written in.
- An internal pilot, the WhatsApp connection (stage 6) and gradual rollout with real customers (section 27).

**In the second version (section 22):** calendar connection and appointment scheduling, and WhatsApp Flows.

**Out of scope:** a free autonomous Agent, automatic setting of prices or commitments, payments, MCP, Meta Business Agent Platform as a core engine, Shadow mode, proactive messages and reminders to customers, voice-message transcription, merging customers and inquiries, duplicate detection, and SLA with smart fallback. Secretary replies from inside the system (section 18.5) are needed only if a dedicated number is chosen.

### 1.1 Success metrics and targets

Targets are **[proposed]** and will be fixed after a baseline measurement.

| Metric | Definition | Baseline (to measure before launch) | Target [proposed] |
|---|---|---|---|
| Inquiry completeness | Share of inquiries in which all asked fields were collected | Does not exist | 85% and above |
| Missed handoffs | Cases where a handoff was required and the bot did not hand off, by weekly sample of 50 conversations, with the target checked on the cumulative 4 weeks (200 conversations) | Does not exist | Up to 2% |
| Wrong information or promise | A price, date or commitment that was not approved | Does not exist | Zero |
| Secretary satisfaction | Score 1 to 5 for inquiry and summary quality, monthly interview | Does not exist | 4 and above |

Additional metrics are measured but are not launch targets: unnecessary handoffs, and cost per conversation (ceiling per decision 10).

### 1.2 Baseline (before launch)

For at least two weeks before activation the following are measured: number of inquiries per day and per week, distribution by type, average response time and the share of inquiries outside working hours. The measurement is manual (a spreadsheet) and is a condition for approving the targets.

## 2. Guiding principles

1. **Separation between the bot engine and the communication channel.** Moving from the test chat to WhatsApp does not change the logic. The Webhook contains no conversational logic.
2. **State survives a server restart.** Conversation state, timers and outgoing messages are stored in the Database and not in process memory.
3. **A defined Workflow with natural-language flexibility.** The LLM understands and phrases; the Workflow Engine decides the step and the next action.
4. **Structured detail collection** using Structured Outputs and server-side validation, including normalization to defined values.
5. **Answers based on approved information only.** No invented information and no unapproved promises, with business checks in code in addition to the model.
6. **Handoff to the secretary is possible at any step.** During bot hours a customer who wrote is not left without a response, except for a closure period defined as silent (section 15.8). During the secretary's working hours the messages appear in the waiting-conversations list.
7. **Separation between a conversation and a business inquiry.** A customer can have several conversations and open several inquiries.
8. **All messages are always stored**, from both sides, even when the bot is off.
9. **Separation between conversation logic and Business Actions.** The model requests a defined action (create an inquiry, check availability, schedule an appointment) and the server verifies it is allowed and executes it. The model does not write to the calendar directly and does not change an inquiry's status on its own.
10. **Planning ahead for media support:** text, images and later voice messages.
11. **Privacy by default.** Data minimization, no storing of sensitive information in structured fields, and a defined retention policy.
12. **Ability to test and compare.** Every bot answer is stored with the prompt version and the model that produced it.
13. **Gradual rollout.** Internal pilot, then a limited launch on an allow-list and safe flows, and only then the full bot hours (section 27).
14. **Idempotent actions.** Every action (message processing, sending, inquiry creation) is safe to run again.
15. **The bot leaves when the secretary answers.** From the moment a secretary writes in a conversation, the bot leaves it and does not return to it except by the rules of section 15.1.

## 3. Users and roles

| Role | Description | Main permissions |
|---|---|---|
| Customer | Contacts the bot, receives a response, leaves details. A man may also contact the bot (for example a gift buyer), see section 16.1 | No UI access |
| Secretary | Handles inquiries, marks "I'm handling" and "return to bot" in a conversation, updates statuses, adds notes, turns the bot on or off manually | Inquiries, notes, statuses, bot control, waiting conversations, "the bot was wrong" report |
| Business owner | Same as the secretary, and also manages the knowledge base, operating hours and settings | Settings, knowledge base, message templates, dashboard |
| System administrator | A technical role: users, logs, costs, prompts and advanced settings (through scripts and configuration files, no UI) | Users, logs and costs, file downloads, advanced settings |

Permissions are defined by role (Role-Based Access). Two-step authentication is **mandatory** for the business owner and the system administrator, and recommended for the secretary (section 23).
