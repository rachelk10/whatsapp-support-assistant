# Specification 3.1 (English), split by section

Full specification of the customer-service bot. **`../BUILD.md` is the source of truth for the first version and wins on any conflict.** Files here contain "Build note" blockquotes where they differ.

Section numbers match the Hebrew original, so references such as "section 15.8" work in both. Customer-facing wording (templates, example conversations) is Hebrew in the original; here it appears as English renderings and the Hebrew is the source of truth.

| File | Sections | Topic |
|---|---|---|
| `00-sections-0-3-overview.md` | 0 to 3 | Reading guide, scope and metrics, principles, users and roles |
| `04-architecture.md` | 4 | Architecture, Worker, Outbox, environments, non-functional requirements |
| `05-06-pipeline-and-intents.md` | 5, 6 | Message pipeline, intents and analysis schema |
| `07-08-conversation-state-and-handoff.md` | 7, 8 | Conversation state, handoff to the secretary |
| `09-10-flows-and-inquiries.md` | 9, 10 | Conversation flows, inquiries |
| `11-14-knowledge-safety-sensitive-customer.md` | 11 to 14 | Knowledge base, answer checks, sensitive content, customer handling |
| `15-bot-activation-by-time.md` | 15 | Bot hours, human handling, Shabbat and holidays |
| `16-message-templates-and-examples.md` | 16 | Templates and example conversations |
| `17-data-model.md` | 17 | Data model |
| `18-secretary-ui.md` | 18 | Secretary interface |
| `19-20-api-and-test-chat.md` | 19, 20 | API, test chat |
| `21-22-whatsapp-and-second-version.md` | 21, 22 | WhatsApp channel, second version (calendar, Flows) |
| `23-25-security-ops-prompts.md` | 23 to 25 | Security and privacy, monitoring and operations, prompts |
| `26-30-testing-rollout-decisions-risks.md` | 26 to 30, appendices A and B | Testing, rollout, build stages, open decisions, risks, enums, default settings |

## Known differences from `BUILD.md`

- Stage numbering: the spec calls the WhatsApp stage "stage 6"; `BUILD.md` has it as stage 7.
- `ScheduleExceptions.mode`: spec appendix A lists `bot_on` / `bot_off`; `BUILD.md` uses `closed` / `secretary_off`.
- `Users.role`: spec has `admin`; `BUILD.md` has only `secretary` and `owner`.
- `escalation_reason` in the spec is `handoff_reason` in `BUILD.md`.
- Retention: spec has four tiers; `BUILD.md` has one 12-month rule (pending legal review).
- MFA: spec requires it for owner and admin; `BUILD.md` requires it for `owner` only. No load tests, WCAG audit, malware scan or penetration tests in the first version.
- `after_hours_check` (unanswered messages) exists only in `BUILD.md`; it supersedes the `late_apology` rule in spec section 15.7.
- The manual "secretary not available today" switch does not clear `human_handling` in `BUILD.md`.
- After a handoff by the bot, spec section 15.1 has the bot leave the conversation at once. In `BUILD.md` the bot keeps answering until the secretary writes or presses "I'm handling it", and adds what the customer writes to the handed-off inquiry (`pending_handoff_inquiry_id`).
