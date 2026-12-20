## 23. Security, privacy and regulation

> Build note: `docs/BUILD.md` sets a basic level for the first version: MFA only for the business owner, a single retention rule, a daily backup with 14-day retention, no load tests and no WCAG audit. `BUILD.md` wins where it is simpler. The legal review items in 23.6 still apply before the pilot.

### 23.1 Authentication and permissions

- **Implementation:** use a well-known authentication library for FastAPI or a managed authentication provider, and not a self-built implementation of passwords, MFA, recovery and lockouts. The choice is made in stage 1, per decision 9. The requirements below are met through them.
- Passwords in strong one-way hashing (Argon2id or bcrypt with a suitable cost), a password policy, login with a short token and refresh, roles (section 18.3), and a limit on failed attempts with a temporary lock.
- **Two-step authentication (MFA): mandatory** for the business owner and the system administrator, and strongly recommended for the secretary (can be required by setting). Methods: an OTP app; backup through recovery codes.
- Revoking tokens on logout and when a user is disabled, and a short validity for access to sensitive data.

### 23.2 Transport, storage and application-level protection

- HTTPS only (HSTS), encryption at rest, secrets in secret management outside the code, encrypted backups with a quarterly restore test.
- Rate limiting, validation of every input, a configured CORS, security headers (CSP, X-Content-Type-Options, X-Frame-Options), and limits on file type and size.
- **XSS protection:** customer text is shown as plain text, with no Markdown or unsanitized HTML (section 18.4); email templates and summary documents are escaped.
- The Webhook signature is checked on every request. SSRF protection when downloading media (Meta domains only).
- Dependencies: automatic scanning and regular updates.

### 23.3 Use of the LLM and media

- Only the information needed for the answer is sent to the model (minimization), without identifiers when possible.
- Check the provider's data-processing terms: no use for training and the retention policy.
- A message to the customer when the first conversation opens: she is talking with a bot, the conversation is saved, and a link to the privacy policy (in the greeting template). Consent and the use of images (Vision) are recorded in a field on the customer.
- Separating system instructions from customer content (Prompt Injection): customer content is sent as marked data; the bot performs only defined actions with validated parameters; access to the current customer's data only; retrieval returns only published content; the output goes through business checks (section 12.2).

### 23.4 Retention policy (proposed values, decision 8)

| Data type | Retention period [proposed] | What happens at the end |
|---|---|---|
| Temporary data: voice messages (audio), raw Webhook events (InboundEvents), backups | 30 days | Deletion |
| Sensitive data and images: messages marked sensitive and customer images | 6 months; images: 90 days after the inquiry closes, if that is shorter | Physical deletion |
| Business data: messages, conversations, inquiries and LLMCallLog metadata | 24 months from the last activity or from the inquiry closing | Deletion |
| AuditLog | 7 years | Deletion |

One deletion task a day (section 4.3) deletes data whose retention period has passed and records the result in the log. There is no automatic anonymization. The values are approved with a legal advisor.

> Build note: `docs/BUILD.md` replaces this four-tier table with one rule (12 months from the last activity in a conversation) for the first version, and lists the final durations as an open decision for legal review.

### 23.5 Data subject rights

A documented manual procedure, with no UI: an access request (exporting all of the customer's data in a readable format) and a deletion request (deleting all data, subject to retention obligations), with identity verification, within 30 days. The business owner or the system administrator handles the request and records it and its handling in the AuditLog.

### 23.6 Law

Beyond the consultation already decided, check with a professional before activation:

- **The Privacy Protection Law and its latest amendment** (Amendment 13): database registration duties, a privacy protection officer depending on scale, a duty to notify about collection, the definition of sensitive information, and information security per the regulations. Check whether the customer database and the medical information require registration or additional arrangements.
- **The Communications Law (Bezeq and Broadcasting), section 30A (spam):** the system does not send proactive or promotional messages. If they are added in the future, check the obligations beforehand.
- **Use of artificial intelligence:** regulatory guidelines and the Privacy Protection Authority's guidelines on bots.
- **WhatsApp's and the LLM provider's terms of use.**

This document is not legal advice, and consulting a lawyer who specializes in privacy is recommended.

### 23.7 Interface security

The rules of sections 18.4 and 23.1. In addition: an authorization audit on every route (an automated test that every route is defined with a role), basic penetration tests before launch (OWASP Top 10), and logging important actions in the AuditLog: login and login failures, access to attachments, blocking a customer, access and deletion requests and user changes. For settings only the name of the updater and the time are stored.

## 24. Monitoring, logs, costs and operations

### 24.1 Basic monitoring

- Structured logs with a correlation id for every message, to follow its path through the pipeline. The logs do not include message content or personal information.
- Errors: WhatsApp API and LLM provider errors (code, message, count), failed processing and sending tasks and failed answer checks are written to the log.
- Costs: LLMCallLog shows cost per conversation and per month, with an alert on exceeding a budget (80% and 100%).
- Email alerts to the business owner and the system administrator: a Webhook failure, repeated errors, LLM provider unavailability, a failure in the daily summary, messages stuck in processing or sending, a budget overrun, and a Worker that is not running.
- Health Check (/health, /ready) and external availability monitoring.

### 24.2 Fallback

When the model is unavailable, the customer receives a message that the inquiry was passed to the secretary, and an inquiry is created with a failure marker. A predefined backup provider (an alternative model) that can be activated in settings is recommended.

### 24.3 Fault runbook

| Fault | Detection | Action |
|---|---|---|
| LLM provider unavailable | Alert, failure rate | Activate an alternative model; if there is none, handoff-only mode; notify the business owner |
| Webhook not receiving | Alert, no incoming messages | Check the signature, tokens and domain; check Meta's status; switch to manual work (channel switch) |
| Messages stuck in processing or sending | Alert, old pending or queued messages | Check the Worker and restart it; tell the secretary to send manually |
| Budget overrun | Cost alert | Limit the model, raise the budget by decision, or switch to handoff |
| A wrong answer | A "the bot was wrong" report | Disable a flow (switch), fix the knowledge base or prompt, run the test set |
| A suspected information leak | A report or alert | Disable the bot, check the AuditLog, contact a legal advisor and the authority as needed |

For every fault: an owner and a short incident record.

### 24.4 Monthly cost estimate

An estimate table is kept and updated with real usage data: LLM (messages, calls per conversation, tokens, model), Embeddings, WhatsApp (pricing per delivered message: Template messages by category and country, and service messages inside the 24-hour window by the monthly quota and current billing rules; incoming customer messages are not charged. Pricing changed in the last year and must be verified on Meta's official pricing page at the start of stage 6), hosting (server, DB, storage, backups), an email service for alerts, domain and email. The largest expected components: LLM and WhatsApp. A monthly ceiling and warnings per decision 10.

### 24.5 Training and maintenance

- **Training the secretary:** an introductory session, a short guide (receiving an inquiry, updating, "the bot was wrong", the bot leaving the conversation, the manual switch), and a simulation in the Staging environment.
- **Who maintains prompts and the knowledge base after launch:** the business owner is responsible for the knowledge base content and templates; the system administrator for prompts, models and configuration. Changing a prompt requires running the test set and approval (section 25).
- **A short monthly review:** questions that were not answered because of a gap in the base, "the bot was wrong" reports, costs and needed changes.

## 25. Prompt and model management

- Prompts are stored as files in the source code (or a configuration folder), with a name, version, model and parameters, and one active version per name. Versions are managed in the code's version control (Git). There is no prompts table and no admin UI.
- **Pinning the model version:** an exact model name with a version or date (Snapshot), not an alias that changes. Upgrading a model is a controlled change.
- LLMCallLog records prompt_name, prompt_version, model and model_version on every call, and every bot message stores the versions that produced it.
- **Changing a prompt, model, schema, retrieval threshold or check rules:** done in code and in a regular deployment, after running the test set (section 26) and comparing with earlier results, and the business owner's approval. Returning to an earlier version is done by deployment.
- Replacing a provider or model is done through the LLM Provider layer and in settings, with no change to the Workflow.
