## 7. Conversation state and conduct rules

### 7.1 Conversation state structure

Conversation state is stored in the Conversations table and contains: a version for concurrency control, the human_handling flag (section 15.1), and the current collection state: current_flow (the flow), step, collected_data (details collected), missing_fields, clarification_attempts (counter of clarification attempts) and current_inquiry_id (the inquiry that was created, if one was). Alongside the state, the message history is stored in the Messages table. There is no separate Threads management: at any moment there is one current state per conversation.

### 7.2 Topic switch and return to a topic

- **One current state.** At any moment the conversation deals with one flow (current_flow).
- **Topic switch:** when the customer opens a topic that requires another flow (for example from purchase to styling), the current state is closed: if at least one detail was collected in it, a partial inquiry is created from it immediately (is_complete = false, partial_reason = topic_switch), and the state is reset to the new flow. If nothing was collected, the state is reset without an inquiry.
- A general question, a price question or a status question is not a topic switch: the bot answers it and continues in the same state.
- **Return to a closed topic:** if the customer returns to the topic of a partial inquiry from the same conversation, the state is reloaded from the inquiry (the collected details and the missing fields), and the message updates the same inquiry without asking. A partial inquiry of the same type from an earlier conversation is handled by rule 10.1, item 3.
- **Another request of the same type:** if in the middle of an inquiry the customer asks for another item of the same type (for example another wig) and confirms it is a separate request, the current inquiry is closed as it stands (partial if fields are missing) and a new inquiry is opened.
- **Preventing a duplicate inquiry:** as long as the current state is linked to an inquiry (current_inquiry_id), messages update it and do not create a new one (section 17.2).

### 7.3 Conversation conduct rules

- **Topic switch:** the previous topic is saved as a partial inquiry (section 7.2) and the bot moves to the new topic. If the new topic concerns an existing inquiry (status, cancellation), it is handled immediately, without switching flow.
- **Correction:** correcting a detail updates it, without asking again about the rest.
- **Several details in one message:** all are captured, and the bot asks only about what is missing.
- **One question at a time** (two related ones if needed), phrased briefly.
- **Cancellation:** the customer can cancel, and the bot confirms without pressing. The inquiry gets status cancelled_by_customer.
- **Loop prevention:** after two to three consecutive misunderstandings in the same step, handoff to the secretary.
- **Customer name:** asked once, when the first inquiry opens, if there is no trusted name in Customers (section 9.9).
- **Return after a pause (default 24 hours):** if the message continues the topic, the bot continues without a summary. If it is unclear, it briefly recalls what was recorded and asks whether to continue.
- **New conversation after 7 days:** see 7.4.

### 7.4 Linking a new conversation to open inquiries

When a new conversation is opened (after 7 days of inactivity), context is also loaded from the customer's inquiries:

- Inquiries created earlier with status new, in progress, waiting for customer or partial (is_complete = false) are loaded into the prompt as a short summary (type, date, missing fields).
- If the first message concerns an open inquiry, the message updates it and does not open a new one (section 10.1).
- An open partial inquiry is not closed when the conversation closes, and the bot asks whether to complete it.
- The summary of the old conversation is stored in Conversations.summary and loaded only when relevant.

### 7.5 Timers

| Timer | Starts from | Duration [proposed] | What happens at the end | Cancelled when |
|---|---|---|---|---|
| Debounce | Customer message | 3 to 5 seconds | The merged messages are processed | A new message arrived (the timer is postponed) |
| Human handling in a conversation (human_handling) | A secretary message in the conversation, or pressing "I'm handling" | Up to 7 days of inactivity | The conversation is closed, the next message opens a new conversation and the bot works again | Pressing "return to bot", or activating the manual switch "secretary unavailable today" |
| Partial inquiry (interrupted collection) | The customer's last message, when she started giving details and did not complete the asked fields | 4 hours [proposed] | A partial inquiry is created (is_complete = false, partial_reason = idle_timeout); the current state stays active | The inquiry was completed, or the customer wrote again (the timer restarts) |
| Return after a pause | A customer message after a pause | 24 hours | The bot takes into account what was collected and asks if needed | Not cancelled, only determines behavior |
| New conversation | The customer's last message in the conversation | 7 days | The next message opens a new conversation | Not cancelled |

Order of precedence: manual switch, then human handling in the conversation, then a calendar exception, then the weekly schedule (section 15). Timers are computed from time fields in the DB and checked in the Worker's periodic scan (section 4.3), so they survive a restart.

> Note for the build: in `docs/BUILD.md` the manual switch does not clear `human_handling`. Where this section says the manual switch returns human-handled conversations to the bot, `BUILD.md` wins.

## 8. Handoff to the secretary and alerts

### 8.1 Situations that require a handoff

| Reason (escalation_reason) | Priority | Note |
|---|---|---|
| customer_requested_human | urgent | An explicit request for a representative |
| complaint | urgent | A complaint, anger, or a sensitive subject |
| refund_or_warranty | urgent | Refund or warranty |
| no_answer_in_kb | normal | A question with no answer, or the base contradicts itself |
| requires_human_decision | normal | A price, a commitment, an exception to policy |
| technical_failure | urgent | A repeated technical failure or invalid model output |
| repeated_misunderstanding | normal | Repeated misunderstandings |
| validation_failed | normal | The answer did not pass a check |
| sensitive_content | urgent | Medical or sensitive information |
| unsupported_media | normal | Unsupported media |
| message_too_old | normal | A message that was not answered and waited longer than the maximum age when the bot was activated (section 15.7) |

In a handoff an inquiry is created or updated with a short summary, a reason and a priority, and the customer receives a message that the secretary will get back to her, with an estimated time based on the secretary's working hours (section 15.3).

Two priority levels operate: urgent and normal.

### 8.2 Immediate alert for urgent handoffs

- A handoff with urgent priority sends an **immediate email alert**. It is recommended to mark the alerts address as urgent (VIP) in the secretary's mail app.
- The alert includes: the customer's name or identifier (phone or external id), reason, a summary line and a direct link to the inquiry.
- If the handoff was created outside the secretary's working hours, the alert is sent anyway (to the business owner, if configured; during a closure period the alert is postponed to the end of the closure, section 15.8), and the inquiry appears in the daily summary.

### 8.3 Urgent inquiries and waiting conversations

- An inquiry with urgent priority is clearly marked in the inquiry list, sorted at the top as long as its status is new, and appears in the daily summary if it was not handled.
- There is no SLA timer, no repeated alerts, no automatic "we received your message" reply during the secretary's working hours, and no smart-fallback mode.
- Conversations in which the customer wrote and has not yet been answered (the bot is off or the conversation is in human handling) are shown in the waiting-conversations list (section 18.1) with the waiting time, and are included in the daily summary.
- The manual switch "secretary unavailable today" allows activating the bot immediately for the whole day, and also returns to the bot conversations that are in human handling (section 15.1).

**Principle:** during bot hours a customer receives an answer or a message that her inquiry was received. During the secretary's working hours the responsibility to answer is the secretary's, and the system makes sure the messages are visible to her.
