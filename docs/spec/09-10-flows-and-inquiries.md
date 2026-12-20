## 9. Conversation flows

When an inquiry opens, the bot identifies the topic. If the topic is unclear, it asks one clarifying question. The **asked** column in the tables means the bot asks about the field, not that the inquiry is blocked without it. If the customer does not know or does not want to answer, the bot asks at most one more time and moves on. The inquiry is created with everything that was given, and the missing fields are recorded in it and shown to the secretary. Field values are normalized per Appendix A.

> Build note: in the first version only 9.1, 9.2, 9.3, 9.6, 9.7 and 9.8 are implemented as flows. Sections 9.4 and 9.5 (order status, appointment change or cancellation) are handled as a plain inquiry to the secretary with a short summary and no promise. See `docs/BUILD.md`.

### 9.1 Wig purchase

| Field | Asked | Notes |
|---|---|---|
| Customer name | Yes, if missing | Section 9.9 |
| Desired color | Yes | Free description or image |
| Length | Yes | Normalized value (Appendix A) |
| Hair type | Yes | Also allowed: "I don't know, I'd like advice" |
| Model or illustrative image | No | An image is stored as an attachment |
| Preferences and additional details | No | Free text |

At the end: an inquiry of type purchase is created with status new, and a summary message to the customer that the details were passed to the secretary.

### 9.2 Upgrade or color change

| Field | Asked | Notes |
|---|---|---|
| Customer name | Yes, if missing | |
| Type of upgrade | Yes | Enum (Appendix A) |
| Wig details | Yes | Description or image |
| Description of the request | Yes | |
| Preferred arrival time | No | |

The inquiry is passed to the secretary. Scheduling appointments against the calendar will be added in the second version (section 22.1).

### 9.3 Styling (סירוק)

| Field | Asked | Notes |
|---|---|---|
| Customer name | Yes, if missing | |
| Type of service | Yes | Enum |
| Requested time | Yes | A date, a range or "as soon as possible"; normalized to Israel time zone |
| Additional details | No | |

The bot collects the request and the secretary schedules the appointment. In the second version the bot will check availability and manage scheduling against the calendar (section 22.1, decision 6).

### 9.4 Order or existing inquiry status

A very common question, for example "is my wig ready?".

- The bot identifies the customer by customer id (phone number, or the channel's external id when there is no phone number) and checks her open inquiries (not other customers').
- The system **does not manage orders or production**. Therefore the inquiry has a customer_visible_status field: a short sentence that the secretary writes and approves, for example "the wig is being worked on, we will update when it is ready". The bot gives the customer only and exclusively this text.
- If there is no approved text: the bot says the request was passed for checking and the secretary will get back at the estimated time, and an inquiry of type order_status is opened or updated with normal priority.
- The bot does not guess completion dates and does not offer estimates.
- If there are several open inquiries, the bot asks which one is meant, with a short description (type and date).

### 9.5 Appointment change or cancellation

| Field | Asked | Notes |
|---|---|---|
| Which appointment | Yes | Identified by an existing inquiry, or by the customer's description (date and time) |
| Action | Yes | Change or cancel |
| Requested alternative time | Only for a change | |
| Reason | No | |

- An inquiry of type appointment_change or appointment_cancel is created and the secretary handles it. The bot does not confirm that the appointment was changed or cancelled, only that the request was passed on.
- Second version: change and cancellation against the calendar, per the rules of section 22.1. A cancellation policy (for example a minimum notice) is set in the knowledge base and is not given by the bot from memory.

### 9.6 Complaint

- A standalone inquiry type complaint, priority urgent.
- Tone: the bot acknowledges the complaint briefly and with empathy, does not apologize on behalf of the business for facts that were not checked, does not argue, does not explain and does not promise compensation.
- Collected: what happened, when, and a link to the order or an earlier inquiry if there is one. Images are accepted and stored.
- Immediate handoff with an alert (section 8.2). The customer is told that the matter was passed for direct handling and that the secretary will get back to her.

### 9.7 Refund and warranty

- A standalone inquiry type refund_warranty, priority urgent.
- The bot does not approve, deny or condition a refund. It may present the business policy only if it appears verbatim in the knowledge base.
- Collected: order or purchase details, a description of the problem, and images.
- Handoff to the secretary with an alert.

### 9.8 Price questions

The bot does not give a price unless it appears in the approved knowledge base. Default wording [for the business owner's approval] (Hebrew original, rendered in English):

> The price depends on the details of the wig and the request, so the secretary will get back to you with an exact offer. I'd be glad to record the details so you can receive a full answer.

- If the customer presses ("just a range", "roughly"), the bot repeats the wording in different phrasing, with no number. Pressing again (twice) triggers a handoff.
- An inquiry of type price_question is created only if the customer gave details. Otherwise the question is recorded in the existing inquiry.

### 9.9 Customer name

- Customers.display_name is collected as follows: if WhatsApp provides a profile name, it is stored in the profile_name field (unreliable), and display_name stays empty until the customer confirms it.
- The bot asks in the first inquiry: "What is your name, so the secretary knows who to get back to?".
- The customer can correct it. A name given for an inquiry updates the customer, and the secretary can edit it.
- If the person says she is contacting on behalf of someone else (a gift buyer, a family member), a contact_for field (name or relationship) is stored in the inquiry, and the customer's name is not overwritten.

### 9.10 Inquiry completion process

When the details the bot asks about are collected, the inquiry is created immediately, without asking for confirmation. The bot writes to the customer in natural language what was recorded, and adds that if something is inaccurate it can be corrected. A correction that arrives later updates the existing inquiry and marks it updated_after_creation. The customer receives a message with the estimated response time based on the **secretary's working hours** (section 15.3).

## 10. Inquiry rules

### 10.1 When a message updates an existing inquiry and when it opens a new one

Order of decision, the first that applies:

1. If the conversation's current state is linked to an inquiry (current_inquiry_id), and the message continues the same topic: **update**.
2. If the intent is a correction, a cancellation or a status question: **update or refer** to the relevant inquiry.
3. If an open inquiry of the same type from the same customer exists, created in the last 14 days [proposed], and the new details complete it: the bot asks whether it is the same request. A positive answer: update. A negative one: a new inquiry. A partial inquiry from the same conversation (partial_reason = topic_switch) is updated without asking.
4. Otherwise: **a new inquiry**.

**An inquiry in handling.** A message that updates an inquiry with status in_progress does not change the status. It adds the update, marks updated_after_creation and shows it highlighted to the secretary, so she knows the content changed after she began handling. An update to a handled inquiry (done) reopens it (section 10.2).

**Inquiries of the same type in the same conversation.** Several inquiries of the same type may exist in the same conversation when the customer confirmed they are separate requests (section 7.2). Duplicate prevention is determined by the inquiry that the current state is linked to (section 17.2).

### 10.2 Statuses

| Status | Meaning | Who changes it |
|---|---|---|
| new | Created and not opened | System |
| in_progress | Being handled | Secretary |
| waiting_customer | Waiting for the customer | Secretary |
| done | Handled | Secretary |
| cancelled_by_customer | The customer cancelled | Bot or secretary |
| closed_no_response | Closed after no response | Secretary |

An inquiry with status done or closed_no_response can be reopened. Every change is recorded in InquiryStatusHistory.

### 10.3 Partial inquiry

**4-hour timer: interrupted detail collection.** If the customer started giving details, did not complete the asked fields and did not write for 4 hours [default, configurable], and at least one detail was collected, an inquiry with what was given is created automatically. It is marked is_complete = false and partial_reason = idle_timeout, and includes the list of missing fields. The current state stays active. If the customer returns, the bot continues and updates the same inquiry. Such an inquiry is included in the daily summary. If the customer returns after the secretary already began handling, 10.1 applies.

**Topic switch.** When the customer moves to another topic, a partial inquiry is created immediately from the previous topic (is_complete = false, partial_reason = topic_switch), if at least one detail was collected in it. If the customer returns to the topic, the same inquiry is updated (section 7.2).

### 10.4 Control fields in the inquiry

| Field | Role |
|---|---|
| priority | normal, urgent |
| is_complete | Whether all asked fields were collected |
| partial_reason | idle_timeout (interrupted collection, 4 hours) or topic_switch (topic change). Defined only when is_complete = false |
| updated_after_creation | Latest timestamp of an update from the customer after the inquiry was created |
| acknowledged_update_at | When the secretary saw the update (removes the highlight) |
| customer_visible_status | Approved text the bot may give (section 9.4) |
| source | bot, secretary, system |
| contact_for | Contacting on behalf of someone else (section 9.9) |

### 10.5 Manual inquiry creation by the secretary

A secretary can create an inquiry (source = secretary), for example after a phone call or a visit to the shop. The screen and the route are defined in sections 18 and 19. The inquiry is attached to an existing or new customer by phone, and goes through schema validation like a bot inquiry.
