## 19. API

> Build note: `docs/BUILD.md` lists the reduced set of endpoints for the first version. Endpoints for customers, dashboard, logs and costs, `/inquiries/{id}/acknowledge`, and `/conversations/{id}/messages` are not needed in the first version. `BUILD.md` wins.

All routes are under /api/v1, except the Webhook and the health check. Principles: API version in the path, pagination, validation on every input, a uniform error format, automatic OpenAPI documentation, role-based authorization on every route, and an Idempotency-Key for sensitive write actions.

| Route | Purpose | Allowed role |
|---|---|---|
| POST /chat/messages | Send a message from the test channel | Tests only |
| GET /chat/conversations/{id}/messages | Conversation history | Secretary and above |
| POST /chat/conversations/{id}/staff-messages | Simulating a secretary message | **Disabled in Prod at the code level** |
| POST /auth/login, /auth/refresh, /auth/logout | Login, refresh, logout | Everyone |
| POST /auth/mfa/verify, /auth/mfa/setup | Two-step authentication | Everyone |
| GET /inquiries | List with filtering, sorting and pagination | Secretary and above |
| POST /inquiries | Manual inquiry creation (source = secretary) | Secretary and above |
| GET /inquiries/{id} | Inquiry details | Secretary and above |
| PATCH /inquiries/{id} | Editing details, priority, customer_visible_status, assignment | Secretary and above |
| PATCH /inquiries/{id}/status | Changing status | Secretary and above |
| POST /inquiries/{id}/acknowledge | Acknowledging an update was seen | Secretary and above |
| POST /inquiries/{id}/notes | Adding a note | Secretary and above |
| GET /inquiries/{id}/attachments/{aid}/url | A signed download link | Secretary and above |
| POST /inquiries/{id}/bot-mistake | Reporting "the bot was wrong" | Secretary and above |
| GET /conversations | List of conversations with filtering | Secretary and above |
| GET /conversations/waiting | Conversations waiting for a human answer | Secretary and above |
| GET /conversations/{id} | A full conversation, current state and summary | Secretary and above |
| POST /conversations/{id}/messages | Sending a secretary message to the customer from inside the system (Idempotency-Key); only if section 18.5 is enabled | Secretary and above |
| POST /conversations/{id}/handling | Turning human handling on and off ("I'm handling", "return to bot") | Secretary and above |
| GET /customers, GET /customers/{id} | List and customer card | Secretary and above |
| PATCH /customers/{id} | Editing details, blocking | Business owner and above |
| GET, PUT /bot/settings | Settings | Business owner and above |
| GET, PUT /bot/work-hours | The secretary's working hours | Business owner and above |
| GET, POST, DELETE /bot/exceptions | Schedule exceptions | Business owner and above |
| POST /bot/override | Manual switch | Secretary and above |
| GET /bot/status | Current state and reason | Secretary and above |
| GET, POST, PUT, DELETE /knowledge/documents | Knowledge base management | Business owner and above |
| POST /knowledge/documents/{id}/publish | Publishing a document | Business owner and above |
| POST /knowledge/reindex | Reindexing (only when retrieval is enabled) | Business owner and above |
| GET, PUT /templates | Message templates | Business owner and above |
| GET /dashboard/summary | Dashboard data | Secretary and above |
| GET /logs/llm, GET /logs/audit | Logs | System administrator |
| GET /costs | Costs by period | Business owner (summary) and system administrator (detail) |
| GET, POST /webhooks/whatsapp | Receiving messages (stage 6) | Meta signature |
| GET /health, GET /ready | Health checks | Open for monitoring |

**Errors:** a uniform structure (code, message, details, correlation_id). **Rate:** limited per user and IP address. **Security:** test and Debug routes are not registered in the router at all in Prod, and not only limited by a setting (section 20.3).

## 20. Test chat interface

An interface in which the bot's behavior is tested before connecting WhatsApp.

> Build note: `docs/BUILD.md` keeps only what the first version needs: sending as a customer, writing as the secretary, the "I'm handling" and "return to bot" buttons, and a mock clock. Failure simulation and button rendering are not needed.

### 20.1 Capabilities

- Sending messages as a customer, including uploading an image and sending unsupported message types (sticker, video, document, location) to test the handling.
- Writing as the secretary, to test handoff scenarios, the bot leaving the conversation and returning.
- Marking "I'm handling" and "return to bot", and testing the bot leaving the conversation when the secretary writes (section 15.1).
- Control of the clock (a mock date and time), including daylight saving change and entering and exiting Shabbat and a holiday.
- Displaying the conversation state: flow, step, details collected and missing fields. At the end the inquiry that was created is shown as the secretary will see it, including a partial inquiry.
- Displaying the analysis output, the chunks retrieved from the knowledge base, the results of the business checks and the prompt version and model.
- Resetting a conversation, creating a fake customer, and loading test scenarios.
- Running a whole scenario set with one click, and showing results against the expectations.

### 20.2 Permissions

Authorized users only (business owner, system administrator), in Dev and Staging environments.

### 20.3 Protection in Prod

Debug mode, the display of the model output and the /staff-messages route **do not exist** in the production build (they are not loaded and not registered, and the code is checked by an automated CI test that verifies the routes return 404 in Prod), and not only disabled by a setting.
