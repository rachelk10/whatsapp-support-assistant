## 15. Operating the bot by time

> Build note: `docs/BUILD.md` simplifies this section for the first version. Differences: (1) no Hebrew-calendar library, so Shabbat and holidays are entered manually as ScheduleExceptions (section 15.8 describes the later automatic version); (2) before the bot answers a message that waited while the secretary was available, it first sends one `after_hours_check` message that introduces itself as a bot and asks whether the customer already received an answer (this replaces the `late_apology` opening in 15.7 for that case). `BUILD.md` wins where they differ.

### 15.1 Decision rules

The bot is active only during hours when the secretary is unavailable, or when the manual switch says so. The decision is made by order of priority (the higher wins):

1. **Manual switch:** automatic (default), on or off, with an optional validity until a certain time.
2. **Human handling in a conversation (human_handling):** from the moment the secretary wrote in the conversation (from the app in a Coexistence connection, from the test channel, or from inside the system if the option in section 18.5 is enabled), or marked "I'm handling", the bot leaves the conversation. It does not answer in it even if by the schedule it is active, and does not return to it after a period of time. The state ends only in one of these: (a) 7 days of inactivity and opening a new conversation, (b) pressing "return to bot" in the conversation, (c) activating the manual switch "secretary unavailable today", which returns to the bot all conversations in this state. A new secretary message in the conversation restores the state.
3. **Exception in the schedule (ScheduleExceptions):** a special day or a date range with a different mode.
4. **The secretary's fixed weekly work schedule, and the derived bot schedule.**

**A conversation in human handling: a new customer message.** The message is stored and marked as waiting, and the bot does not analyze it and does not collect details. During the secretary's working hours the conversation appears in the waiting-conversations list. During bot hours exactly one message is sent (template handled_ack: "We are closed now. The message was received and the conversation was passed to the secretary, who will get back to you during working hours."), at most once in every bot-hours period (Conversations.last_handoff_ack_at). The message is included in the daily summary.

### 15.2 Secretary working hours versus bot hours

The system defines the **secretary's working hours** (WorkHours): for every weekday, the ranges of hours in which she is available. The **bot hours** are the complement: any time that is not the secretary's working hour, plus exceptions and pauses. Two values are derived from one source so they do not contradict each other.

The secretary's working hours are also used for: the estimated response time to the customer (15.3) and the time of the daily summary.

### 15.3 Estimated response time

The message to the customer about the response time is based on the secretary's working hours and on the defined exceptions, including Shabbat and holidays (section 15.8), in general wording and not as a commitment: "The secretary will get back to you during working hours, usually by the end of the next working day". The exact wording is set in a message template (section 16). If the bot is not sure, it uses general wording without a date.

### 15.4 When the bot is off

- The message is stored, and the bot will receive the full context when it becomes active. Handling of messages that were not answered when activating is defined in section 15.7.
- There is no automatic reply, because the secretary is available at that time. If she is not actually available, she activates the manual switch (section 8.3).
- In the secretary UI an alert and a waiting-conversations list are shown.

### 15.5 Entering a conversation the secretary has already written in

The bot enters a conversation the secretary has already written in only in these cases: a new conversation (after 7 days of inactivity) whose earlier history includes secretary messages, a manual return through "return to bot", or activating the manual switch. In these cases:

- Loading the entire history, including the secretary's messages with a role on every message. In a long conversation: a summary of the old part and the latest messages in full.
- Extracting details from the whole conversation, so as not to ask again about what was already answered.
- The bot does not contradict what the secretary said and does not set prices or commitments. On a topic that depends on the secretary it says she will get back during working hours.

### 15.6 Transitions

- **At the end of the bot's active period:** for every conversation the bot handled, an inquiry is created or updated with a summary, and it is included in the daily summary.
- **Switching off in the middle of a conversation:** the next messages are stored and the bot does not answer. The secretary is available at that time, so there is no automatic message.
- **Daylight saving change:** all computations are in Israel time (Asia/Jerusalem) using a time-zone library, and are checked in unit tests (section 26).

### 15.7 Activating the bot: messages that were not answered

- On every transition of the bot from off to active (start of bot hours, manual switch, return to bot) a check (backlog_check) runs, which looks for customer messages received while the bot was off and not yet answered. A message the secretary already answered is not considered unanswered.
- **A message within the maximum age:** if the message is still relevant, the bot handles it and answers immediately, according to its operating rules. The maximum age is **24 hours** by default, and can be changed manually in settings (backlog_max_age_hours in BotSettings). For a message received during a closure period (section 15.8) the age is measured from the end of the closure.
- **A message older than the maximum age:** does not receive an automatic answer. It is handed to human review: an inquiry is created or updated with escalation_reason = message_too_old and priority normal, and the conversation is shown in the waiting-conversations list.
- **A conversation in human handling:** is not included in this check. Its messages stay in the waiting-conversations list, and one handled_ack message is sent in it per section 15.1.
- **Wording:** in the answer to a message that waited more than two hours [proposed] the answer opens with the sentence "Sorry for the wait." (template late_apology).

### 15.8 Shabbat, holiday eves and holidays

The system automatically identifies Shabbat and Israeli holidays and treats them as closure periods, so there is no need to enter every date in ScheduleExceptions.

- **Source of dates:** a library for computing the Hebrew calendar and the entry and exit times of Shabbat and holidays by the business's city (chosen in stage 1). The periodic scan (section 4.3) generates ScheduleExceptions from them with source = auto_calendar. Any exception can be added, cancelled or corrected manually.
- **Period:** from the entry time of Shabbat or the holiday until its exit. Friday and a holiday eve are determined by the regular WorkHours, or by a manual exception.
- **Behavior in a closure period:** the bot sends no messages. Messages are stored and handled at the end of the closure per section 15.7 [open decision 18]. If the business owner wants an automatic reply on Shabbat in the future, another setting value will be added.
- **Alerts and counting:** the estimated response time and the daily summary skip the closure period. Email alerts to staff are also postponed to the end of the closure.
- **Maximum age for messages:** a message received during a closure period is measured from the end of the closure for the maximum age (section 15.7), so it is not handed to human review only because of the length of the closure.
- **Tests:** entering and exiting Shabbat, a holiday that falls on a weekday, two consecutive holiday days and daylight saving change (section 26).
