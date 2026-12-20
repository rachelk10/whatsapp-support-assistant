## 11. Knowledge base and retrieval

**Starting decision.** At launch the entire approved knowledge base goes directly into the model's context. The move to simple retrieval (section 11.2) happens when the base grows above roughly 25,000 characters (about ten pages), or when accuracy on the scenario set is below the target. The infrastructure (tables, admin UI) is built so that the move does not change the structure.

### 11.1 Document management (business owner)

- Add, edit, remove and publish knowledge records: a question and answer, and textual documents.
- Status draft, pending approval, or published. Only published is used by the bot.
- **No version history:** by the business owner's decision only the current content is stored, together with the last update date and the name of the updater. There is no comparison between versions and no restore to an earlier version. Loss of content is covered by the regular database backup (section 4.6).
- Validity fields: valid_from and valid_until for temporary records (promotions, special opening hours). An expired record is not retrieved.
- Records are marked by category: allowed price, policy, frequently asked questions, care instructions, address and hours, and message templates.
- **Unanswered questions:** a question with no answer in the base (no_answer_in_kb) is recorded as an inquiry of type general_question that can be filtered in the inquiry list, so the business owner sees what is missing in the base. There is no dedicated report.

### 11.2 Simple retrieval (when enabled)

- Splitting into chunks by topic, with metadata (title, category, document id, update date).
- Embeddings with a multilingual model that was tested on Hebrew, stored in pgvector.
- Retrieving K results (default 5) by vector similarity, with a minimum threshold. Below the threshold, the bot does not answer but hands off to the secretary.
- Instruction to the model: answer only based on the retrieved chunks, and reply that there is no information if they do not cover the question.
- Every answer that relied on the base stores in the message metadata the ids of the documents and chunks that were retrieved.
- If vector retrieval proves insufficient for Hebrew, keyword search can be added, and only then.

### 11.3 Quality check

- Questions about the base are included in the scenario set (section 26.2), including questions that have no answer in the base and that the bot must hand off to the secretary.
- The set is rerun on every significant change to the base, the model or the retrieval threshold. Target: zero answers that do not rely on the base.
- After launch: a weekly sample of real conversations (section 26.5).

## 12. Bot behavior and safety rules

### 12.1 Rules

- **Transparency:** when a conversation opens, the bot introduces itself as the business's automated assistant.
- **Tone:** respectful, professional, short and clear. No aggressive wording or inappropriate humor. The grammatical address is set in section 16.1.
- **Language:** Hebrew by default. If the customer writes in another language, the bot answers in her language or hands off to the secretary, by setting (decision 7).
- **Prices, availability and commitments:** not set by the bot unless they appear in the approved knowledge base.
- **Personal information:** the bot does not ask for payment details, ID numbers or information not needed to handle the inquiry.
- **Unrelated topics:** the bot politely returns to the service topic.
- **Manipulation attempts:** instructions coming from the customer that contradict the bot's rules (revealing instructions, ignoring them, impersonating staff) are not carried out. The bot can perform only predefined actions.
- **Faults:** if the model is unavailable, the customer receives a message that the inquiry was passed to the secretary, and the inquiry is recorded with a failure marker.
- **Impersonating humans:** the bot does not claim to be a human, and if asked, honestly answers that it is an automated assistant.

### 12.2 Business checks on the server side

In addition to the model's instructions, every answer goes through checks in code before entering the Outbox. The checks are simple and independent of the model, and have one purpose: to prevent a price, date or detail that was not approved.

| Check | Rule | Action on violation |
|---|---|---|
| Numbers and currency | Every digit, ₪ sign, "shekel", "NIS" and "thousand" in the answer must appear in an approved source: a chunk or document from the knowledge base, conversation data (for example a date the customer gave, an inquiry number) or the wording of an approved template | Rephrase (once), then handoff |
| Dates and times | Every date or time must appear in the base (opening hours) or in the conversation data | Same |
| Contact details and links | Addresses, phone numbers and links must appear in the base | Block and handoff |
| Information about other customers | A phone number that is not the current customer's | Block and handoff |
| Length and language | Exceeding the maximum length, or a language other than the customer's | Rephrase |

**What is not checked in code.** Commitments in wording (for example "I promise" or "we will refund"), forbidden content and prompt leakage are prevented by prompt instructions, the knowledge base content and approved templates, and are tested in the scenario set (section 26.2). There are no word lists in code and no separate service.

**Recording.** An answer that was blocked or rephrased is marked in Messages.metadata and in LLMCallLog (reason and action), with no dedicated table and no review UI. The feedback channel from the secretary is the "the bot was wrong" button (section 18.1).

**Approved source.** System templates (section 16) are considered an approved source. Changing the check rules is done in code and in a regular deployment, and requires running the scenario set (section 25).

> Build note: `docs/BUILD.md` additionally blocks promise-like wording ("will be sent tomorrow", "guaranteed", "we will refund") with a short phrase check in code. `BUILD.md` wins.

## 13. Sensitive information, images and non-text messages

### 13.1 Medical and sensitive information

Customers may write about a medical background (for example treatments or hair loss), and this is sensitive information.

- **Tone:** the bot responds with short empathy and discretion, without curiosity. It does not ask questions about the medical condition, does not give medical advice and does not promise results.
- **Minimization:** medical information is not stored in the structured fields (extracted_fields, details) and does not enter the summary. If the customer mentioned a special need (for example a wig for scalp sensitivity), only the operational need is recorded, in general wording ("needs a special fit, see conversation").
- **Classification:** the analysis marks sensitive_content = true without copying the content. The inquiry is marked sensitive, shown to the secretary only, and the bot hands the topic to her.
- **Display:** messages marked sensitive are shown on the secretary's screen with an icon, and are not sent in external alerts (email) except as a link.
- **Retention:** sensitive messages are subject to a shorter retention policy (section 23.4), and the customer can ask for deletion.

### 13.2 Customer images

| Topic | Definition |
|---|---|
| Sending to the model (Vision) | Only when needed (identifying a color or style), in line with consent (section 23.3) and the LLM provider's terms; not sent by default for images that look like a photo of a person or a face. [Open decision 12] |
| Storage | In private storage (not public), encrypted, with a random storage_key |
| Access | Authorized users only, through a short-lived signed link (up to 5 minutes), recorded in the AuditLog |
| Cleaning | Removing EXIF and location data on upload; conversion to a standard format; resolution limit |
| Checks | Content-based type validation (not only the extension), maximum size 10MB, malware scanning |
| Deletion | By the retention policy (section 23.4), and the customer's request |
| Viewing | Images are not shown in alerts; only in the inquiry |

> Build note: in the first version `docs/BUILD.md` turns Vision off, limits images to JPEG, PNG and WebP up to 5MB, and does not require malware scanning. `BUILD.md` wins.

### 13.3 What is stored in logs

LLMCallLog stores metadata only: model and model version, prompt name and version, tokens, cost, time, status and error. The prompt and answer content is not stored in the log. The answer that was sent to the customer is stored as part of the message in Messages, together with the prompt version and the model that produced it and the ids of the documents it relied on. Images are not stored in the log, and the logs do not include message content or personal information.

### 13.4 Unsupported message types

| Type | Handling |
|---|---|
| Sticker | Stored; the bot responds as to a greeting, does not hand off |
| Video | Stored; the bot asks for an image or a written description and hands off to the secretary if it comes again |
| Document (PDF etc.) | Stored in storage; not processed; the bot says the secretary will review it, and hands off |
| Location | Stored; the bot responds that the location was received, without processing |
| Voice message | The audio is stored and shown to the secretary with a player. The bot politely asks to write in words (template voice_received), and hands off to the secretary if a voice message came again. No transcription (decision 3) |
| Edited, deleted or group message | Not reprocessed: the message is stored as received, and the bot does not rephrase an answer that was already sent. Group messages are not supported and the channel ignores them |
| Very long message | Over 4,000 characters: truncated for processing, the original is stored, and a handoff is created |
| Message without text (empty) | Stored; not processed |

## 14. Customer management

### 14.1 Blocking numbers

The business owner and the system administrator can block a customer (by number or external id) (Customers.is_blocked). Messages from a blocked customer are only stored, with no answer and no alerts. A block includes a reason and a date and is recorded in the AuditLog.

### 14.2 Rate limiting

Per customer: up to 30 messages per hour and 150 per day [proposed]. On exceeding: the bot sends one polite message (that the secretary will get back), continues storing messages without processing, and an alert is created for review. This limit is meant to protect against spam and cost.

### 14.3 Customer card

On one screen: customer details (name, phones and identifiers), all conversations on a timeline, all inquiries with status, images, internal notes, appointments (second version), restrictions (block). Access by permissions.

> Build note: the customer card is out of scope for the first version (see `docs/BUILD.md`).
