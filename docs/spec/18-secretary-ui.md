## 18. Secretary UI

> Build note: `docs/BUILD.md` defines a minimal UI for the first version: five screens (inquiry list, inquiry details, conversation, waiting conversations, settings), no dashboard, no customer card and no in-system replies. `BUILD.md` wins; this section is the full target.

### 18.1 Screens

1. **Login** (including two-step authentication for roles that require it).
2. **Inquiry list:** filtering by type, status, priority, date, source and search by name, phone or external id; sorting; highlighting new inquiries, urgent inquiries and inquiries updated after creation; marking incomplete inquiries and sensitive inquiries; counts by status; a button to create an inquiry manually.
3. **Inquiry details:** the details that were collected (editable), the missing fields, a summary, attached images (viewed by a signed link), the conversation history, internal notes, changing status and priority, editing customer_visible_status, and a **the bot was wrong** button.
4. **Conversation list:** all conversations with search, filtering (active, waiting, handled by the secretary, bot off), and a full conversation view with sender roles (no delivery and read statuses; a message that was not sent is clearly marked), and the buttons "I'm handling" and "return to bot" (section 15.1).
5. **Waiting conversations:** conversations in which the customer wrote while the bot was off or the conversation was in human handling and has not yet been answered, with waiting time.
6. **Customer card** (section 14.3).
7. **Bot control:** current state and reason, the manual switch, "secretary unavailable today", a schedule view.
8. **Basic dashboard:** counts of new, in-handling and open inquiries by type and status, open urgent inquiries, waiting conversations, and monthly cost (for the business owner and the system administrator).
9. **Settings:** the secretary's working hours, exceptions (including Shabbat and holidays, section 15.8), the maximum age for unanswered messages, timers, email addresses for alerts, summary time, system messages, message templates.
10. **Knowledge base** (business owner): records and publishing.
11. **Logs and costs** (system administrator): LLMCallLog, errors and cost by day and by conversation. Users are created and managed by a script and the authentication library, and prompts are stored in files in code (section 25).
12. **Downloading attachments:** through a signed link, recorded in the AuditLog.

The conversation history shows the customer's, the bot's and the secretary's messages. Messages that the secretary sent from inside the system (if section 18.5 is enabled) are shown with the sender's name. Delivery and read statuses are not shown: a message that failed to send is clearly marked ("not sent") with an option to retry. Messages sent from the app are shown when they are received in the system (Coexistence connection, section 21.2). In the test chat the secretary is simulated.

### 18.2 Daily summary

- Sent at the start of a working day (default 08:30, Israel time), and on working days only.
- **Channel:** email and an alert in the UI. WhatsApp is not a default channel.
- **Content:** new inquiries not yet handled by type, including incomplete inquiries, inquiries created outside working hours, urgent handoffs that remain open, inquiries updated after creation, inquiries waiting for the customer for more than two days, waiting conversations, and send failures. Every item has a direct link.
- If there are no items: skip or a short message (a setting).
- The email contains no sensitive content or images, only links.

### 18.3 Permissions

| Action | Secretary | Business owner | System administrator |
|---|---|---|---|
| Inquiries, notes, statuses, bot control | Yes | Yes | Yes |
| Creating a manual inquiry | Yes | Yes | Yes |
| Settings and hours | No | Yes | Yes |
| Knowledge base and templates | No | Yes | Yes |
| Blocking a customer | No | Yes | Yes |
| Access and deletion requests (manual procedure) | No | Yes | Yes |
| Users (by script) | No | No | Yes |
| Logs, costs and prompts | No | View costs | Yes |

### 18.4 UI requirements

Hebrew with full RTL support, a phone-friendly display, server-side pagination, accessibility (section 4.6), and protection against XSS: **all text written by a customer is shown as plain text (escaped)**, with no HTML, with a strict CSP and link sanitizing (only http and https, opened with noopener). Images are shown only through a signed link.

### 18.5 Secretary replies from inside the system (conditional on decision 4: needed only if a dedicated number is chosen)

**Needed only with a dedicated number.** With Coexistence the secretary answers from the app, and the system identifies her messages by the echo event and moves the conversation to human handling (section 15.1). With a dedicated number (decision 4) there is no app for the secretary, so this section is mandatory. When it is enabled, the following rules apply.

The secretary can write a message to the customer and send it from the system UI, and it is sent on her behalf. A link that opens WhatsApp outside the system is not enough.

- **Location:** a compose and send field on the inquiry details screen and in the full conversation view (section 18.1), in every channel the system is connected to, including the test channel.
- **Sending:** the message is stored in Messages with sender_role = secretary, direction = outbound and the secretary's sent_by_user_id, and is sent through the Outbox and Channel Adapter like any outgoing message. The delivery status is not shown, and a send failure is shown to the secretary with an option to retry.
- **On behalf of the secretary:** the message is marked in the UI as a secretary message, with the sender's name. It is sent as written, and is not rephrased by the bot and not checked by the answer checks.
- **Effect on the bot:** sending a message from inside the system moves the conversation to human handling (section 15.1), and removes the "waiting conversation" marker.
- **Priority over the bot's answer:** a secretary message takes priority over a bot answer that is being phrased or is in the send queue. The phrasing is cancelled and the send is prevented, and the event is logged (sections 4.4 and 5.1).
- **WhatsApp service window (stage 6):** free text is sent only inside the service window (section 21.1). Outside the window the UI shows this, and allows sending an approved Template only.
- **Message type:** text messages only, and the text is shown as plain text (section 18.4).
- **API and permissions:** POST /conversations/{id}/messages, for the secretary and above and with an Idempotency-Key (section 19). The route is active in all environments, and it is different from the secretary-simulation route in the test chat (/chat/conversations/{id}/staff-messages), which is disabled in Prod.
