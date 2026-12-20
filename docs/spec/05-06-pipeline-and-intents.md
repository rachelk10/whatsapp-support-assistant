## 5. Incoming message processing pipeline

### 5.1 Pipeline steps

1. **Receive and store.** The message is received from the channel, converted to the internal format and stored in Messages. Storing is idempotent by external_message_id: a message that was already stored is not processed again. On WhatsApp the Webhook verifies the signature, stores the raw event and returns a valid response immediately, and processing continues in the Worker (section 21.1). Messages of unsupported types (section 13.4) are handled already at this step.
2. **Pre-checks.** Whether the customer is blocked, whether she exceeded the rate limit (section 14), whether the bot is active now (section 15), and whether the conversation is in human handling (section 15.1). If the bot is off or the conversation is in human handling, the message is stored without processing, and a waiting-conversation marker is created.
3. **Debounce.** The Worker processes a conversation only 3 to 5 seconds after its last message (section 4.3). Consecutive messages are merged into one processing.
4. **Per-conversation lock** (Advisory Lock or a version field), so two messages of the same conversation are not processed in parallel.
5. **Load context.** Conversation state, relevant history, a previous summary, the customer's open inquiries (section 7.4), and customer preferences.
6. **Analysis step (LLM, structured output):** intent, extracted details, corrections, request for a human, need for handoff, sensitivity classification.
7. **Workflow Engine update:** which fields are missing, what the next step is, whether to open a new inquiry or update an existing one (section 10.1).
8. **Phrasing step (LLM):** an answer based on the state, the missing field and information retrieved from the knowledge base.
9. **Business checks in code** (section 12.2). On violation: rephrase (once), and if it fails again, hand off to the secretary.
10. **New-message check before sending.** If a new message from the customer arrived while the model was thinking, the answer is not sent. The system returns to step 5 with the new message (up to 2 cycles; beyond that the answer is sent and the next cycle handles the new message). **Priority to a secretary message:** if the secretary sent a message in the conversation while the model was phrasing an answer (from the app, from the test channel, or from inside the system if the option in section 18.5 is enabled), the secretary's message takes priority. Creation of the bot answer is cancelled (an active model call is cancelled, or its result is discarded), the answer is not written to the Outbox and not sent, and the conversation moves to human handling per section 15.1. The event is recorded in LLMCallLog (status = cancelled_secretary_priority) and in Messages.metadata, with the id of the secretary message.
11. **Write to the Outbox** and update the conversation state in the same transaction. The actual send is done by outbox_send.
12. **Logging.** Every model call is recorded in LLMCallLog with the prompt version and model (section 25).

### 5.2 Failure handling

| Failure | Handling |
|---|---|
| The model is unavailable or timed out | One retry; then a Fallback message to the customer and a handoff to the secretary with a failure marker |
| Invalid structured output | One retry, then handoff |
| Business checks failed twice | Handoff to the secretary with reason validation_failed |
| DB write error | The message stays pending and is processed again, with no send to the customer |
| Send failed | Retries with Backoff, then marking failed and an alert |

## 6. Intents, structured output and mapping to inquiry types

### 6.1 Intents the system recognizes

Wig purchase, upgrade or color change, styling, general question, price question, order or existing inquiry status, appointment change, appointment cancellation, complaint, refund or warranty request, request to talk to a representative, correction of a previous detail, cancelling the current request, greeting or unrelated topic, unclear message.

### 6.2 Mapping table: intent → inquiry type → behavior

| Intent | Inquiry type (inquiry_type) | Default behavior |
|---|---|---|
| purchase | purchase | Flow 9.1 |
| upgrade_or_recolor | upgrade | Flow 9.2 |
| styling | styling | Flow 9.3 |
| general_question | general_question | Answer from the knowledge base; an inquiry only if there is no answer |
| price_question | price_question | Defined wording (9.8), no price, inquiry to the secretary |
| order_status | order_status | Flow 9.4, check existing inquiries |
| appointment_change | appointment_change | Flow 9.5 |
| appointment_cancel | appointment_cancel | Flow 9.5 |
| complaint | complaint | Flow 9.6, urgent handoff |
| refund_or_warranty | refund_warranty | Flow 9.7, handoff |
| request_human | handoff_request | Immediate handoff (section 8) |
| correction | (existing inquiry) | Update a field in the active inquiry |
| cancel_request | (existing inquiry) | Status cancelled_by_customer |
| greeting_or_offtopic | none | A short answer and returning to the topic |
| unclear | none | One clarifying question |

> Build note: in the first version only purchase, upgrade, styling, general_question/price_question, complaint and refund_warranty are implemented as flows. The other intents create an inquiry to the secretary with a short summary (see `docs/BUILD.md`). The extra intent `already_answered` (from the "unanswered message" rule in `BUILD.md`) is also recognized.

### 6.3 Structured output of the analysis step

| Field | Description |
|---|---|
| intent | The main intent (Enum from section 6.2) |
| secondary_intents | Additional intents in the same message (for topic switching) |
| confidence | Confidence level 0 to 1 |
| extracted_fields | Extracted details, each value normalized per Enum (Appendix A) or null |
| customer_name | A name given in the message, if given |
| corrections | Fields the customer is correcting |
| customer_requests_human | An explicit request for a representative |
| needs_escalation | Whether a handoff is needed |
| escalation_reason | Reason (Enum), if needed |
| urgency | normal, urgent |
| sentiment | neutral, negative, angry |
| sensitive_content | Whether the message includes medical or sensitive information (section 13.1), without the content of that information |
| language | Language of the message |

The output is validated by schema (Pydantic). A value not in the list is normalized to other, with the original text in a separate field. Invalid output: one retry, then handoff.
