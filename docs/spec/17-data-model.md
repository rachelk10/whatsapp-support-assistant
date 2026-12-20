## 17. Data model

> Build note: `docs/BUILD.md` has a shorter table list for the first version and wins where they differ. In particular: `ScheduleExceptions.mode` is `closed` or `secretary_off` with optional `time_from` and `time_to`; `Users.role` is `secretary` or `owner`; `Conversations` also has `last_after_hours_check_at`; and `Inquiries` uses `handoff_reason` for the reason a conversation was handed off (named `escalation_reason` below). `KnowledgeChunks`, `NotificationLog`, `InquiryStatusHistory` and `KnowledgeDocuments` extras are not needed in the first version.

Tables are defined in PostgreSQL. Timestamps are stored in UTC and displayed in the Israel time zone. Enum values are detailed in Appendix A.

### 17.1 Tables

| Table | Main fields | Notes |
|---|---|---|
| Customers | id, external_id, external_channel, phone_e164 (unique when present; nullable), profile_name, display_name, is_blocked, blocked_reason, created_at, updated_at | Identified by phone or by the channel's external id (at least one is required; unique by (external_channel, external_id)); the approved name is separate from the profile name |
| Conversations | id, customer_id, channel, status, version, human_handling, human_handling_since, last_handoff_ack_at, last_customer_message_at, last_staff_message_at, awaiting_human, summary, current_flow, step, collected_data (JSONB), missing_fields, clarification_attempts, current_inquiry_id, created_at | A new conversation after 7 days of inactivity; status: active or closed; the current collection state is stored in the conversation (section 7.1); human_handling ends when the conversation closes (section 15.1) |
| Messages | id, conversation_id, direction, sender_role, channel, external_message_id (unique when present), type, text, attachment_id, processing_status, processing_started_at, delivery_status, delivery_error, attempts, next_attempt_at, reply_to_id, sent_by_user_id, metadata (JSONB), created_at | All messages are always stored, even when the bot is off; processing_status is for processing incoming messages (section 4.3); delivery_status follows the Outbox (internal, not shown to the secretary) |
| InboundEvents | id, channel, external_event_id, payload_enc, signature_valid, status (received, processed, failed), received_at, processed_at, expires_at | A raw incoming event, stored before processing (section 21.1); deleted per section 23.4 |
| Inquiries | id, customer_id, conversation_id, type, status, priority, details (JSONB), summary, customer_visible_status, source, assigned_to, escalation_reason, missing_fields, is_complete, partial_reason, updated_after_creation, acknowledged_update_at, contact_for, is_sensitive, created_at, updated_at, closed_at | A business inquiry; the details in `details` are validated by schema |
| InquiryNotes | id, inquiry_id, user_id, text, created_at | Internal notes |
| InquiryStatusHistory | id, inquiry_id, from_status, to_status, changed_by, changed_at | Status history |
| Attachments | id, message_id, inquiry_id, storage_key, mime_type, size_bytes, sha256, exif_removed, scan_status, deleted_at, created_at | The file itself is in external private storage |
| KnowledgeDocuments | id, title, content, category, status, valid_from, valid_until, updated_by, updated_at | Knowledge base documents |
| KnowledgeChunks | id, document_id, document_updated_at, chunk_index, text, embedding, metadata | Needed only when retrieval is enabled (section 11.2) |
| MessageTemplates | id, key, version, text, is_active, updated_by, updated_at | Message templates (section 16) |
| Users | id, name, email, role, is_active, last_login_at, and the other authentication fields the library provides (password, MFA, failed attempts) | UI users (section 23.1) |
| WorkHours | id, weekday, start_time, end_time, is_active | The secretary's working hours |
| ScheduleExceptions | id, date_from, date_to, mode, source (manual, auto_calendar), note, created_by | Exceptions to the schedule (a special day, a vacation) |
| BotSettings | key, value (JSONB), updated_by, updated_at | Settings, the manual switch, system messages, timer values, last_summary_date |
| NotificationLog | id, user_id, channel, kind, inquiry_id, status, sent_at, error | Alerts |
| BotMistakeReports | id, message_id, inquiry_id, reported_by, category, comment, status, created_at | The "the bot was wrong" button |
| LLMCallLog | id, conversation_id, purpose, model, model_version, prompt_name, prompt_version, tokens_in, tokens_out, cost_estimate, latency_ms, status, error, correlation_id, created_at | Metadata only (section 13.3) |
| AuditLog | id, user_id, action, entity_type, entity_id, details, ip, created_at | Important actions only (section 23.7) |

### 17.2 Rules

- **A conversation and an inquiry are separate entities.** A customer can have several conversations and open several inquiries. One conversation can produce several inquiries, and every inquiry is linked to the conversation in which it was created.
- **Indexes:** Customers.phone_e164 and (external_channel, external_id); Messages by (conversation_id, created_at) and by (processing_status, created_at); Messages.external_message_id unique; Inquiries by (status, priority, type, created_at) and by (customer_id, status); and a vector index on KnowledgeChunks when retrieval is enabled.
- **Deletion:** logical deletion for business entities; physical deletion per the retention policy and the customer's request (section 23.4).
- **Customer identification:** every Customers record must have at least one of phone_e164 or external_id (a CHECK constraint), so conversations and inquiries can be attached even when there is no phone number.
- **Validation:** the `details` of every inquiry type is validated by schema per type; unknown fields are rejected.
- **Transactions:** creating an inquiry, updating the conversation state and writing to the Outbox happen in the same transaction.
- **Preventing a duplicate inquiry:** the inquiry created in a conversation is stored in Conversations.current_inquiry_id. As long as the current state is linked to an inquiry, messages update it and do not create a new one, and inquiry creation is idempotent (a retry after a crash checks whether an inquiry was already created for the same state). Another inquiry of the same type in the same conversation is created only with the customer's confirmation (section 7.2). An inquiry without a bot conversation (manual creation by the secretary) is not subject to this rule.
