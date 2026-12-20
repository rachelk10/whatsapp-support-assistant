## 21. WhatsApp Cloud API integration (stage 6)

> Build note: this section is built last (stage 7 in `docs/BUILD.md`), only after stages 1 to 6 work in the test chat. Meta's technical details and policies change, so verify them against Meta's current documentation at the start of the stage.

**Purpose:** connect a WhatsApp channel through a WhatsApp Cloud API Adapter, based on Meta's official API, with no change to the bot logic. Meta provides only the communication channel: receiving messages (Webhooks), sending, media, interactive messages, Flows and Templates. The logic, data and processes stay in our system. Meta's technical details and policies change, and must be verified against the current documentation at the start of the stage.

### 21.1 Implementation requirements (stage 6)

- **Webhook:** registration verification (GET), signature verification of every incoming request (X-Hub-Signature-256) before any processing, and returning a valid response immediately. The Webhook contains no conversational logic: it verifies, stores and queues a task.
- **Store before processing and idempotency:** every incoming event is stored (InboundEvents) before it is processed. Meta resends events that were not answered with a valid response, for up to 7 days at decreasing frequency, so duplicates are a normal situation. Double processing is prevented by the message id (wamid, Messages.external_message_id unique), with no reliance on arrival order. A crash in the middle of processing is handled by the task queue (section 4.3).
- **Sending:** through the Cloud API and from the Outbox (section 4.4), with error handling, retries with Backoff and storing the external message id (wamid) to match a late failure event. Of the status events only a failure (failed) is handled, which updates delivery_status; delivered and read events are not stored and not shown to the secretary. A message that cannot be sent, after exhausting retries, is marked failed, shown to the secretary as an unsent message and included in the daily summary.
- **Development and test tools:** Meta's official Postman collections for testing requests against the API, so as not to write every request from scratch, and a test number in the Staging environment.
- **Media:** download from Meta's servers and storage in private storage, including EXIF cleaning and type validation (section 13.2).
- **Sender identification:** if Meta does not provide a phone number, the customer is identified by the channel's external id (Customers.external_id), independent of a phone number.
- **Unsupported messages:** per section 13.4.
- **Service window and Template messages:** a free message is possible only inside the window opened by the customer's message, and outside it approved Template messages are required. The rules are checked against current documentation. The bot does not send proactive messages (section 1).
- **Business verification and Template approval:** take time, so start them early.
- **Central switch:** disabling the channel and returning to manual work.

### 21.2 Phone number and the secretary's work (stage 6)

The secretary answers today from her phone. The preferred option for testing is connecting the existing number through **Coexistence**, which allows continuing to use the WhatsApp Business app while also connecting the API, so the system also receives the secretary's messages sent from the app. The alternative is a dedicated number for the bot. With Coexistence the secretary answers from the app, and the bot identifies her messages by the echo event and leaves the conversation (section 15.1). With a dedicated number there is no app, so answering from inside the system (section 18.5) is mandatory at launch. The schedule and the manual switch work in both cases.

Points to verify against Meta's documentation before the decision:

- The number must be registered in the WhatsApp Business app (not the regular one), version 2.24.17 and above (per current documentation). A number already connected to the API cannot be converted to Coexistence.
- The app must be opened at a minimum frequency (about once every 13 days) and must not be deleted.
- Companion devices disconnect during connection, and only some can be reconnected.
- Eligibility depends on the age and quality of the account's activity.
- History sync is one time and happens during onboarding: up to six months of text and two weeks of media. Skipping it requires disconnecting and reconnecting. It must be decided in advance (decision 5). The sync happens within 24 hours of connecting. The synced history, after removing identifiers and subject to section 23.6, can be used to build the scenario set (section 26.2).
- Messages the secretary sends from the app are received as a separate event (echo; in Meta's documentation: smb_message_echoes), and move the conversation to human handling (section 15.1). If the echo event is not received, the secretary uses the "I'm handling" button. Messages from unsupported companion devices are not received.
- Messages from the app are free, and messages through the API are charged per Meta's pricing (included in the cost estimate, section 24.4).
- **Connection method and provider type:** Coexistence connection is done through Embedded Signup (version 4 and above; versions 2 and 3 were deprecated on October 15, 2026), and per the documentation a Tech Provider or Solution Partner setup is required. It must be clarified in stage 1 whether a single business can connect this way directly, or whether an intermediary provider (BSP) or registration as a Tech Provider is needed. If there is no practical way, the alternative is a dedicated number (decision 4).
- **Service window:** the 24-hour window applies to the Cloud API only. A message the secretary sends from the app does not open it and does not extend it, so the bot sends free text only inside a window opened by a customer message.
- **Changes in the app after connecting:** per the documentation, 1:1 conversations and contacts sync in both directions; group conversations do not sync; disappearing messages, view-once messages and live location are disabled in 1:1 conversations; existing broadcast lists become read-only and new ones cannot be created; and some business tools (for example greeting and away messages, quick replies, labels, catalog and voice and video calls) are not supported in the connection. Verify against the documentation which of them are available, and show this to the secretary before the decision, especially if she relies today on quick replies and labels. The system templates (section 16) can replace some of them.
- **Throughput:** a number used both in the app and in the API is limited to a fixed throughput of 20 messages per second, which is enough for the capacity in section 4.6.
- Meta's policy on bots and artificial intelligence on the business channel.

### 21.3 Tests and deployment (stage 6)

Tests with a test number: a wrong Webhook signature (rejected), duplicate messages and resending from Meta, out-of-order messages, a send failure, media, unsupported message types, buttons and lists with a fallback to text, messages at different hours. Gradual deployment per section 27.

### 21.4 Buttons and lists (stage 6)

**Principle.** WhatsApp UI components are a display layer only. The Workflow Engine decides which question is asked and what the options are, the WhatsApp Adapter displays them, and the server determines the inquiry state and the allowed actions. Components can be added without changing the Workflow.

- **Reply Buttons and lists:** for choosing among a small number of closed options: the inquiry type when a conversation opens, yes or no questions (for example "is it the same request?", section 10.1), choosing an inquiry when several are open (section 9.4) and choosing a service type in styling. Reply buttons are limited to three options, and a list is used when there are more. The length and count limits are checked against the documentation at implementation time.
- **Button identifiers:** every button carries an identifier (payload) that includes an action type and an inquiry id. The press is received as an event, does not go through LLM analysis and is stored as a message of type button_reply. The button wording comes from an approved template and not from the model.
- **Fallback to text:** it is always possible to answer with free text, and a customer who writes instead of pressing is handled as usual. When the component is unavailable (for example a device or version that does not show it), the Adapter sends the options as text. Interactive messages are sent only inside the service window.
- **WhatsApp Flows:** in the second version (section 22.2).
- **What is not done:** the whole conversation is not replaced by forms, and Meta Business Agent Platform is not used as the conversation engine.

## 22. Second version: calendar connection and WhatsApp Flows

This section describes intent only and is not part of the first version. It will be detailed and completed before development starts, after the first version works with real customers. In earlier versions of the document this stage was called "stage 7".

### 22.1 Calendar connection and appointment scheduling (second version)

- **Interface (Calendar Adapter):** checking availability for a range and a service type, creating an appointment, cancelling and changing.
- **Flow:** on a styling request (and later an upgrade), the bot offers available times, the customer chooses, and the bot creates an appointment and stores it in Appointments. For change and cancellation (section 9.5) it works against the existing appointment.
- **Business Actions:** checking calendar availability, creating an appointment, cancelling and changing an appointment (section 4.2). The model requests an action, and the server checks and executes it.
- **Appointments table:** id, customer_id, inquiry_id, calendar_event_id, starts_at, ends_at, status, created_at.
- **Rules:** duration per service type, vacation days (no times are offered on them), buffer time between appointments, a cancellation policy from the knowledge base, preventing duplicates by locking, and handling change and cancellation. Dates and times from the calendar's suggestion are considered an approved source in the answer checks (section 12.2).
- **Failure:** if the calendar is unavailable or there is no suitable time, the bot hands off to the secretary.
- **Reminders to the customer before an appointment:** not included, because the bot does not send proactive messages.
- **Needs clarification:** the type of API of the existing calendar, the authentication method and the limits.
- **Open decision 6:** whether an appointment is set finally or stored as pending the secretary's approval (Appointments.status = pending_approval).

### 22.2 WhatsApp Flows (second version)

- **What it is:** structured forms and screens inside WhatsApp, mainly suited to appointment scheduling (choosing a service, date and time). Their value depends on the calendar connection, so start them only after it.
- **Interface only:** the availability check and storing the appointment happen on our server through Business Actions (section 22.1), and a screen that depends on availability receives its data from our Endpoint, encrypted per Meta's requirements.
- **Limits per the documentation:** Flows are supported on Android 6 and above and on iPhone with iOS 12 and above, and are not supported on companion devices such as WhatsApp Web. Therefore a fallback path in text or buttons is mandatory for every Flow (section 21.4). The response times required of the Endpoint and the limits on using Flows outside the service window are checked against the documentation before implementation.
- **What is not done:** the whole conversation is not replaced by forms.
