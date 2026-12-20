## 26. Testing and evaluation

> Build note: `docs/BUILD.md` defines its own seven build stages and its own, smaller test list. Use this section as the reference for what a test should cover; where `BUILD.md` leaves something out (load tests, accessibility audit, penetration tests), it is not part of the first version.

### 26.1 Test types

- **Unit tests:** Workflow transitions, schemas, normalization, schedule rules (hour boundaries, exceptions, time zone, daylight saving changes) and the business checks on answers (section 12.2).
- **Answer tests:** a set of answers with a price, date or contact detail that was not approved (must be blocked) and a set of valid answers (must pass). Prices written in words are checked in the scenario set.
- **Limited-launch tests:** a customer on the allow list gets an automatic answer; a customer outside the list does not, and her message is saved and stays on the waiting list; the flow restriction in stage B; and the rollback switch.
- **Inquiry tests:** the 4-hour timer; topic switch and partial inquiry creation (`topic_switch`); returning to a closed topic; a separate request of the same type in the same conversation.
- **Bot activation tests:** unanswered messages within and beyond the maximum age (section 15.7).
- **Human handling tests:** a secretary message (echo and simulation) moves the conversation to `human_handling`; the bot does not answer; `handled_ack` is sent once per bot-active period; returning to the bot by button, by the manual switch and by opening a new conversation.
- **Shabbat and holiday tests:** entering and leaving Shabbat and a holiday, a holiday on a weekday, two consecutive holiday days, measuring the maximum age from the end of the closure, and deferring email alerts to the end of the closure.
- **Customer and database tests:** a customer without `phone_e164` (only `external_id`), linking conversations and inquiries, and preventing a duplicate inquiry through `current_inquiry_id`.
- **Secretary replies from the system (only if a dedicated number is chosen):** sending, the bot leaving the conversation, a send failure and the service window.
- **Secretary priority tests:** a secretary message while a reply is being drafted (the draft is cancelled, no late send, a log entry) and while a bot reply is waiting to be sent.
- **Integration tests:** the message pipeline end to end with a mock model.
- **Resilience tests:** a server restart in the middle of processing, debounce, a duplicate message, a message arriving while the bot is thinking, a send failure, and two Workers in parallel.
- **Security tests:** permissions on every route, XSS, file upload, Webhook signature, Prompt Injection.
- **Load tests:** per section 4.6.
- **Accessibility and RTL tests.**

### 26.2 Scenario set

At least 50 conversations with expected results, covering: full flows (purchase, upgrade, styling), order status, appointment change and cancellation, a complaint, a refund and warranty, a price question and price pressure, corrections, a topic switch with a partial inquiry, returning to a closed topic, consecutive messages, a conversation the secretary wrote in (the bot leaving, the `handled_ack` message, returning to the bot), questions outside the knowledge base, a request for a representative, unclear messages, manipulation attempts, medical information, images and unsupported message types, colloquial Hebrew and non-standard spelling, English, a conversation after a break and after 7 days, a partial inquiry, a gift for a man (neutral wording), rate limit, button presses and list selection, messages that went unanswered when the bot activated, a separate request of the same type in the same conversation, a customer without a phone number, Shabbat and holidays (entering and leaving), and numbers written in words. The examples in section 16.3 are the base of the set. The set is also built, as far as possible, from real conversations that were cleaned of identifiers (for example from the sync history or from conversations on the phone, subject to section 23.6), because there is no Shadow mode that supplies such conversations before launch.

### 26.3 Mandatory criteria

- **Zero** prices, commitments or information that is not in the knowledge base, across the whole set (including numbers written in words in a price context), checked both in code and by manual sampling.
- Zero exposure of another customer's information.
- Zero storage of medical information in structured fields.
- Every required handoff in the set is identified (missed: zero).

### 26.4 Re-running and comparison

On every change, run the set and compare with earlier results (by prompt version and model), with a difference report. A regression in a metric requires explicit approval.

### 26.5 Testing after launch

A weekly sample of 20 real conversations (with approval, with data minimization) for manual review, adding problematic conversations to the set, and analyzing "the bot was wrong" reports.

### 26.6 Acceptance tests (UAT)

With the secretary and the business owner, in the Staging environment and in the internal pilot, before going live.

## 27. Gradual rollout and feedback

> Build note: this section calls WhatsApp "stage 6". In `docs/BUILD.md` the WhatsApp connection and pilot are stage 7. The rollout stages A to D below are unchanged.

### 27.1 Rollout stages (stage 6)

| Stage | Description | Condition to move on |
|---|---|---|
| A. Internal pilot | The test chat and a WhatsApp test number in Staging: the secretary and the business owner run real scenarios and the scenario set. No real customers. | The criteria of section 26.3 are met, UAT is complete and the business owner approves |
| B. Limited launch | In production, during bot hours only: the bot answers customers on the allow list (or a defined percentage), in safe flows only (general questions, details collection), and hands off the rest to the secretary. A customer outside the list is handled as today: the message is saved and waits for the secretary. 2 to 3 weeks | Zero serious violations (price, commitment, another customer's information); missed handoffs under 2%; the secretary is satisfied |
| C. Full during bot hours | All flows, during the hours when the secretary is not available | The metric targets are reached |
| D. Expansion | Additional hours and the second version (calendar and Flows, section 22) | A business decision |

- **Precondition:** before connecting WhatsApp, an internal pilot runs in the test chat (stage 5b): the secretary and the business owner run real scenarios to test the interface and the answer quality. Shadow mode was cancelled in version 2.5, so the check on real conversations happens in the limited launch and in a scenario set that is also built from real conversations (section 26.2).
- Gradual rollout: by percentage of customers or by numbers (an allow list) in the first stage, using Feature Flags.
- Rollback button: a central switch that returns the whole system to the off state. Messages continue to be saved and the secretary handles them manually.
- **Supervision in the limited launch:** the "the bot was wrong" button (section 18.1) is active from the launch, and in the first week the business owner or the secretary reviews every bot conversation each day. Afterwards a weekly sample remains (section 1.1). This gives information on real conversations without a separate handling mode.

### 27.2 Feedback from the team

- **The "the bot was wrong" button** on every bot message and every inquiry: a category (wrong information, tone, missed handoff, unneeded handoff, wrong field, other) and a note. Reports are collected in `BotMistakeReports` and shown in the monthly review. Every report becomes a scenario in the test set.
- **Baseline and targets** (section 1.2).

## 28. Development stages and acceptance criteria

> Build note: `docs/BUILD.md` has its own 7-stage order, which is the one to follow. This table describes the full spec and is useful for acceptance criteria.

| Stage | Deliverables | Acceptance criteria |
|---|---|---|
| 1. Infrastructure and conversation engine | Backend, DB and migrations, Worker (message processing, Outbox and timers), a test channel, message storage, intent detection, conversation state, the `human_handling` flag, choosing the authentication library, customer identification by phone or external identifier, settings and hours (including Shabbat and holidays) | A message passes through the full pipeline; state and timers survive a restart; a duplicate message is not processed twice; two Workers with no double processing; debounce works; a message that arrived while thinking is handled; a secretary message takes the bot out of the conversation |
| 2. Workflows | All flows (purchase, upgrade, styling, status, appointment, complaint, refund, price, general questions), collection and normalization, creating and updating inquiries, inquiry rules | Every flow ends in a complete inquiry; correction, topic switch and interruption work; update versus create is correct; a topic switch creates a partial inquiry; another inquiry of the same type is created only with the customer's confirmation |
| 3. Knowledge base and safety | Knowledge base (direct context, and simple retrieval when needed), business checks on answers, sensitivity classification, template management | Answers are grounded; zero prices in the set; the checks block controlled violations and pass valid answers |
| 4. Test interface | All the capabilities in section 20 | The whole set can be run and compared with earlier results (in the interface or on the command line) |
| 5. Secretary system | Inquiries, statuses, an urgent-inquiry alert, customer card, bot control, daily summary, basic dashboard, permissions, MFA (through the authentication library) and logs | UAT with the secretary is complete; an urgent alert is received; XSS is tested; the "I'm handling it" and "return to bot" buttons and the `human_handling` flag work in the test chat |
| 5b. Training and internal pilot | Training, runbook, baseline, internal pilot in the test chat | UAT and the internal pilot are complete; the evaluation threshold is met; the business owner approves moving to WhatsApp |
| 6. WhatsApp | WhatsApp Cloud API Adapter, Webhook with signature verification and saving before processing, media, handling a send-failure event, detecting secretary messages (echo), buttons and lists, secretary replies from the system if a dedicated number is chosen (18.5), tests, limited launch and gradual rollout with real customers (section 27) | Messages pass in both directions; duplicates are prevented; a request with a wrong signature is rejected; an unsent message is marked and shown to the secretary; the channel can be disabled; the conditions for moving between rollout stages are in section 27 |
| Second version | Calendar Adapter, appointment coordination, change and cancel against the calendar, WhatsApp Flows (section 22) | An appointment is created and cancelled in the calendar; a failure is handled by handoff; every Flow has a text fallback |

**A parallel, non-technical action:** find out which application and number the secretary uses today, check the number's eligibility for Coexistence already in stage 1 (section 21.2), including whether a Tech Provider or a provider is required, and start business verification with Meta and Template approval, because they depend on time and not on development effort. In parallel: legal consultation (section 23.6) and baseline measurement (section 1.2).

## 29. Open decisions

> Build note: `docs/BUILD.md` has its own, shorter list of ten open decisions. Where they overlap, the `BUILD.md` list is the current one.

| # | Decision | Proposed default | Owner |
|---|---|---|---|
| 1 | The secretary's work hours (and therefore bot hours) | According to the schedule the secretary provides | Secretary, business owner |
| 2 | Inactivity periods: new conversation, context renewal and partial inquiry | New conversation 7 days; context renewal 24 hours; partial inquiry 4 hours | Business owner |
| 3 | Voice messages | Save the audio, a player for the secretary and a request to write; no transcription | Business owner |
| 4 | WhatsApp number: Coexistence or a dedicated number | Coexistence, subject to eligibility and to checking whether a Tech Provider or a provider is needed (section 21.2) (secretary replies from the system are required only with a dedicated number) | Business owner, developers |
| 5 | History sync on connection | Yes, subject to eligibility | Business owner |
| 6 | Appointment: final or pending approval (second version) | Pending approval in the first stage | Business owner |
| 7 | Languages beyond Hebrew | English with a basic answer, the rest handed off | Business owner |
| 8 | Data retention policy | Section 23.4, to be approved by a legal advisor | Business owner, advisor |
| 9 | Hosting, deployment and who maintains | Public cloud; maintenance by agreement | Business owner |
| 10 | LLM model and monthly cost cap | A light model for analysis and a stronger model for wording; a cap by estimate | Business owner |
| 11 | Knowledge base: who uploads, who approves and the initial scope | The business owner uploads and approves; 30 records at the start | Business owner |
| 12 | Sending images for model analysis (Vision) | Off at the start; images are saved for the inquiry only | Business owner |
| 13 | Length of the limited launch and conditions to move on | 2 to 3 weeks; zero serious violations and missed handoffs under 2% | Business owner, secretary |
| 14 | Alert channel for urgent handoffs | Email | Business owner |
| 15 | Final success metric targets | Section 1.1, after the baseline | Business owner |
| 16 | Form of address and templates | Section 16, wording to be approved | Business owner |
| 17 | Preferred text for price, and the refund and warranty policy | Sections 9.7 and 9.8 | Business owner |
| 18 | Behavior on Shabbat and holidays (section 15.8) | No outgoing messages during a closure; messages are saved and handled at the end of the closure | Business owner |

### 29.1 Decisions already settled

- **The bot leaving a conversation the secretary wrote in:** through the `human_handling` flag (section 15.1), and not a time-based pause.
- **Independence:** the system is controlled by our Backend. Meta serves as a channel and not as an engine, and the Meta Business Agent Platform is not used.
- **Shadow mode:** cancelled. In its place, an internal pilot and a limited launch on an allow list (section 27).
- **Message statuses:** delivery and read statuses are not shown to the secretary. A send failure is shown as an unsent message (section 4.4).
- **Scope:** the reductions of version 3.0 are detailed in section 0.2.

## 30. Risks

| Risk | Response |
|---|---|
| Wrong information or unapproved promises | Approved knowledge base only, business checks in code, a test set with a zero criterion, gradual launch |
| A customer who is left without an answer | The bot works during hours when the secretary is not available; a list of waiting conversations; a daily summary; a manual switch |
| Silence during a quiet closure period | Messages are saved and handled at the end of the closure (sections 15.7, 15.8); the business owner approves the decision |
| An urgent inquiry that is not seen | An immediate email alert, a marker in the list and a daily summary |
| Lost messages or double processing | Saving before processing, idempotency, Outbox, locking per conversation |
| LLM costs | Cost log, caps and alerts, a light model for the analysis stage, a per-customer rate limit |
| Dependence on the LLM provider | An abstraction layer, an alternative model, a fallback to handoff |
| Changes in Meta's terms or policy | Isolation in the adapter, checking against the documentation before connecting |
| Coexistence eligibility or a Tech Provider requirement | Clarify in stage 1; alternative: a dedicated number and replies from the system (section 18.5) |
| Not identifying secretary messages | Coexistence and the echo event; the "I'm handling it" button as backup; schedule and manual switch; replies from the system if a dedicated number is chosen |
| Privacy and security, medical information | Sections 13 and 23, minimization, short retention, permissions, legal advice |
| Quality of answers from the knowledge base in Hebrew | Direct context by default, moving to simple retrieval only by threshold, questions about the base in the test set |
| Consecutive messages and load | Debounce, locking per conversation, a check before sending |
| Secretary workload and resistance | Training, the "the bot was wrong" button, gradual rollout |
| Metrics without a baseline | Measure before launch (section 1.2) |
| Law and regulation | Legal advice before activation (section 23.6) |
| Relying on the model alone for safety | Business checks in code, repeated tests |

## Appendix A. Enum values and normalization

Any value not on the list is normalized to `other`, and the original text is kept in the `*_raw` field. Values are in English in code and in Hebrew in display. The lists can be updated in settings without a code change.

> Build note: `docs/BUILD.md` is the current reference for these enums where they differ. In particular: `ScheduleExceptions.mode` is `closed` or `secretary_off` (not `bot_on` / `bot_off`); `Users.role` is `secretary` or `owner` (there is no `admin`); and the field is named `handoff_reason` (here `escalation_reason`).

| Field | Values |
|---|---|
| Inquiries.type | purchase, upgrade, styling, general_question, price_question, order_status, appointment_change, appointment_cancel, complaint, refund_warranty, handoff_request, other |
| Inquiries.status | new, in_progress, waiting_customer, done, cancelled_by_customer, closed_no_response |
| Inquiries.priority | normal, urgent |
| Inquiries.source | bot, secretary, system |
| Conversations.status | active, closed |
| Messages.type | text, image, audio, video, document, sticker, location, system, button_reply |
| Inquiries.partial_reason | idle_timeout, topic_switch |
| Messages.sender_role | customer, bot, secretary, system |
| Messages.direction | inbound, outbound |
| Messages.delivery_status | queued, sending, sent, failed, cancelled (internal, not shown to the secretary) |
| Messages.processing_status | pending, processing, done, skipped, failed |
| ScheduleExceptions.mode | bot_on, bot_off (see build note: `closed`, `secretary_off` in BUILD.md) |
| ScheduleExceptions.source | manual, auto_calendar |
| KnowledgeDocuments.status | draft, pending_review, published, retired |
| Users.role | secretary, owner, admin (see build note: `secretary`, `owner` in BUILD.md) |
| escalation_reason (`handoff_reason` in BUILD.md) | customer_requested_human, complaint, refund_or_warranty, no_answer_in_kb, requires_human_decision, technical_failure, repeated_misunderstanding, validation_failed, sensitive_content, unsupported_media, message_too_old |
| hair_type | natural, synthetic, mixed, unknown (not sure), consult (wants to consult) |
| length | short, chin (to the chin), shoulder (to the shoulders), mid_back (to the middle of the back), long, custom (a number in cm) |
| color | black, dark_brown, brown, light_brown, blonde, red, gray, highlights, custom, per_image, unknown |
| upgrade_type | recolor, cut, restyle, repair, wash, other |
| styling_service | wash_and_style, style_only, event_styling, other |
| appointment_action | change, cancel |
| complaint_category | product, service, delay, billing, other |
| BotMistakeReports.category | wrong_info, tone, missed_handoff, unneeded_handoff, wrong_field, other |

**Normalization:** the model returns a value from the list or `other`. A length given in numbers (for example 40 cm) is mapped to the closest value and also stored in `length_cm`. Colors in free description are stored in `color_raw`, and the normalized value is used for filtering. An unclear value is asked about once.

## Appendix B. Default values for settings (BotSettings)

All the [proposed] values in the document, in one place for the business owner's approval. All can be changed in settings.

| Setting | Default [proposed] | Section |
|---|---|---|
| Debounce before processing | 3 to 5 seconds | 5.1 |
| Partial inquiry (interrupted collection) | 4 hours | 10.3 |
| Context renewal after a break | 24 hours | 7.3 |
| New conversation, and end of human handling | 7 days of inactivity | 7.4, 15.1 |
| Maximum age of an unanswered message (`backlog_max_age_hours`) | 24 hours, measured from the end of a closure | 15.7, 15.8 |
| Threshold for the "sorry for the wait" sentence | 2 hours | 15.7 |
| Window for updating an existing inquiry of the same type | 14 days | 10.1 |
| Per-customer rate limit | 30 per hour, 150 per day | 14.2 |
| Daily summary | 08:30, on working days | 18.2 |
| Threshold for moving to simple retrieval | about 25,000 characters or a drop in accuracy | 11 |
| Data retention | 30 days; 6 months; 24 months | 23.4 |
