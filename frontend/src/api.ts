export type AuthState = "ok" | "mfa_required" | "mfa_setup_required";

export interface Me {
  id: number;
  name: string;
  email: string;
  role: "owner" | "secretary" | "demo";
  mfa_enabled: boolean;
  state: AuthState;
}

export interface MfaSetup {
  secret: string;
  otpauth_uri: string;
}

export interface TestCustomer {
  id: number;
  name: string | null;
  display_name: string | null;
}

export interface ChatMessage {
  id: number;
  direction: "inbound" | "outbound";
  sender_role: "customer" | "bot" | "secretary" | "system";
  text: string | null;
  processing_status: string | null;
  delivery_status: string | null;
  created_at: string;
  metadata: Record<string, unknown>;
}

export interface ChatInquiry {
  id: number;
  type: string;
  status: string;
  priority: "normal" | "urgent";
  handoff_reason: string | null;
  summary: string | null;
  details: Record<string, unknown>;
  missing_fields: string[];
  is_complete: boolean;
  partial_reason: string | null;
  updated_after_creation: boolean;
  contact_for: string | null;
  created_at: string;
}

export interface Chat {
  customer: TestCustomer;
  conversation: {
    id: number;
    status: "active" | "closed";
    human_handling: boolean;
    awaiting_human: boolean;
    current_flow: string | null;
    step: string | null;
    collected_data: Record<string, unknown>;
    missing_fields: string[];
  } | null;
  messages: ChatMessage[];
  // A customer message is waiting for the bot while the bot is active.
  bot_typing: boolean;
  inquiries: ChatInquiry[];
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
  }
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

async function request<T>(method: Method, path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new ApiError(response.status, error?.code ?? "unknown");
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  me: () => request<Me>("GET", "/auth/me"),
  login: (email: string, password: string) =>
    request<void>("POST", "/auth/login", { email, password }),
  logout: () => request<void>("POST", "/auth/logout"),
  mfaSetup: () => request<MfaSetup>("POST", "/auth/mfa/setup"),
  mfaEnable: (code: string) => request<Me>("POST", "/auth/mfa/enable", { code }),
  mfaVerify: (code: string) => request<Me>("POST", "/auth/mfa/verify", { code }),
};

const chat = (id: number) => `/test-chat/customers/${id}`;

export const testChat = {
  customers: () => request<TestCustomer[]>("GET", "/test-chat/customers"),
  createCustomer: (name: string) =>
    request<TestCustomer>("POST", "/test-chat/customers", { name }),
  get: (id: number) => request<Chat>("GET", chat(id)),
  sendAsCustomer: (id: number, text: string) =>
    request<{ duplicate: boolean }>("POST", `${chat(id)}/messages`, {
      text,
      // Only in a secure context (https or localhost); otherwise the server makes one.
      client_message_id: typeof crypto.randomUUID === "function" ? crypto.randomUUID() : undefined,
    }),
  sendAsSecretary: (id: number, text: string) =>
    request<void>("POST", `${chat(id)}/secretary-messages`, { text }),
  takeOver: (id: number) => request<void>("POST", `${chat(id)}/handling`),
  returnToBot: (id: number) => request<void>("POST", `${chat(id)}/return-to-bot`),
  reset: (id: number) => request<void>("POST", `${chat(id)}/reset`),
  clock: () => request<Clock>("GET", "/test-chat/clock"),
  setClock: (now: string | null) => request<Clock>("PUT", "/test-chat/clock", { now }),
};

export interface Clock {
  now: string;
  mocked: boolean;
  bot_mode: BotMode;
  reason: string;
}

// --- The secretary interface ---

export type InquiryStatus =
  | "new"
  | "in_progress"
  | "waiting_customer"
  | "done"
  | "cancelled_by_customer"
  | "closed_no_response";
export type Priority = "normal" | "urgent";
export type SenderRole = "customer" | "bot" | "secretary" | "system";
export type BotMode = "active" | "secretary_available" | "closed";

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface CustomerRef {
  id: number;
  name: string | null;
  phone: string | null;
}

export interface InquiryItem {
  id: number;
  type: string;
  status: InquiryStatus;
  priority: Priority;
  customer: CustomerRef;
  summary: string | null;
  is_complete: boolean;
  updated_after_creation: boolean;
  conversation_id: number | null;
  created_at: string;
}

export interface Note {
  id: number;
  author: string;
  text: string;
  created_at: string;
}

export interface Inquiry extends InquiryItem {
  handoff_reason: string | null;
  partial_reason: string | null;
  fields: Record<string, unknown>;
  missing_fields: string[];
  contact_for: string | null;
  customer_visible_status: string | null;
  is_sensitive: boolean;
  closed_at: string | null;
  notes: Note[];
  /** What she wrote about this inquiry, word for word. */
  customer_messages: { id: number; type: string; text: string | null; created_at: string }[];
  /** Her other open inquiries, urgent first. */
  other_open: { id: number; type: string; priority: Priority }[];
}

export interface InquiryFilter {
  status?: InquiryStatus[];
  priority?: Priority;
  q?: string;
  page?: number;
}

export interface Message {
  id: number;
  sender_role: SenderRole;
  type: string;
  text: string | null;
  created_at: string;
  not_sent: boolean;
  queued: boolean;
  mistake_reported: boolean;
}

export interface Conversation {
  id: number;
  status: "active" | "closed";
  customer: CustomerRef;
  human_handling: boolean;
  handoff_pending: boolean;
  awaiting_human: boolean;
  messages: Message[];
  has_more: boolean;
  inquiries: {
    id: number;
    type: string;
    status: InquiryStatus;
    priority: Priority;
    created_at: string;
  }[];
}

export interface Waiting {
  conversation_id: number;
  customer: CustomerRef;
  waiting_since: string;
  human_handling: boolean;
}

export type MistakeCategory =
  | "wrong_info"
  | "tone"
  | "missed_handoff"
  | "unneeded_handoff"
  | "wrong_field"
  | "other";

export interface BotStatus {
  mode: BotMode;
  reason: string;
  active: boolean;
  secretary_off_today: boolean;
  secretary_returns: string | null;
  now: string;
}

export interface WorkRange {
  // As Python's date.weekday(): Monday is 0, Sunday is 6.
  weekday: number;
  start_time: string;
  end_time: string;
}

export interface ScheduleException {
  id?: number;
  date_from: string;
  date_to: string;
  time_from: string | null;
  time_to: string | null;
  mode: "closed" | "secretary_off";
  note: string | null;
}

export interface BotSettings {
  alert_email: string;
  admin_email: string;
  daily_summary_time: string;
}

export interface KnowledgeRecord {
  id: number;
  title: string;
  content: string;
  category: string;
  status: "draft" | "published";
  is_dummy: boolean;
  hidden: boolean;
  valid_from: string | null;
  valid_until: string | null;
  in_use: boolean;
}

export interface Costs {
  month_cost: string;
  monthly_cap: string;
}

/** Hebrew names from config/labels.toml. */
export interface Labels {
  flows: Record<string, string>;
  fields: Record<string, string>;
  values: Record<string, Record<string, string>>;
  types: Record<string, string>;
  reasons: Record<string, string>;
  [section: string]: unknown;
}

function query(filter: InquiryFilter): string {
  const params = new URLSearchParams();
  for (const status of filter.status ?? []) params.append("status", status);
  if (filter.priority) params.set("priority", filter.priority);
  if (filter.q?.trim()) params.set("q", filter.q.trim());
  if (filter.page) params.set("page", String(filter.page));
  const text = params.toString();
  return text ? `?${text}` : "";
}

export const staff = {
  labels: () => request<Labels>("GET", "/labels"),
  inquiries: (filter: InquiryFilter) =>
    request<Page<InquiryItem>>("GET", `/inquiries${query(filter)}`),
  inquiry: (id: number) => request<Inquiry>("GET", `/inquiries/${id}`),
  setStatus: (id: number, status: InquiryStatus) =>
    request<Inquiry>("PATCH", `/inquiries/${id}/status`, { status }),
  setVisibleStatus: (id: number, text: string) =>
    request<Inquiry>("PATCH", `/inquiries/${id}`, { customer_visible_status: text }),
  addNote: (id: number, text: string) =>
    request<Note>("POST", `/inquiries/${id}/notes`, { text }),
  conversation: (id: number, before?: number) =>
    request<Conversation>("GET", `/conversations/${id}${before ? `?before=${before}` : ""}`),
  waiting: () => request<Waiting[]>("GET", "/conversations/waiting"),
  setHandling: (id: number, on: boolean) =>
    request<void>("POST", `/conversations/${id}/handling`, { on }),
  reportMistake: (messageId: number, category: MistakeCategory, comment: string) =>
    request<void>("POST", `/messages/${messageId}/mistake`, { category, comment }),
  botStatus: () => request<BotStatus>("GET", "/bot/status"),
  setSecretaryOff: (on: boolean) => request<BotStatus>("PUT", "/bot/secretary-off", { on }),
  workHours: () => request<WorkRange[]>("GET", "/bot/work-hours"),
  setWorkHours: (ranges: WorkRange[]) => request<WorkRange[]>("PUT", "/bot/work-hours", ranges),
  exceptions: () => request<ScheduleException[]>("GET", "/bot/exceptions"),
  addException: (exception: ScheduleException) =>
    request<ScheduleException>("POST", "/bot/exceptions", exception),
  removeException: (id: number) => request<void>("DELETE", `/bot/exceptions/${id}`),
};

export interface DemoMessage {
  id: number;
  sender_role: SenderRole;
  text: string | null;
  created_at: string;
}

export interface DemoInquiry {
  id: number;
  type: string;
  priority: Priority;
  is_complete: boolean;
  created_at: string;
}

export interface DemoChat {
  messages: DemoMessage[];
  bot_typing: boolean;
  bot_mode: BotMode;
  inquiries: DemoInquiry[];
}

/** The demo screen: the business owner plays a customer. Not in production. */
export const demo = {
  chat: () => request<DemoChat>("GET", "/demo/chat"),
  send: (text: string, clientMessageId: string) =>
    request<void>("POST", "/demo/messages", { text, client_message_id: clientMessageId }),
  newConversation: () => request<void>("POST", "/demo/new-conversation"),
  inquiry: (id: number) => request<Inquiry>("GET", `/demo/inquiries/${id}`),
  labels: () => request<Labels>("GET", "/demo/labels"),
};

export const owner = {
  settings: () => request<BotSettings>("GET", "/bot/settings"),
  setSettings: (settings: Partial<BotSettings>) =>
    request<BotSettings>("PUT", "/bot/settings", settings),
  knowledge: () => request<KnowledgeRecord[]>("GET", "/knowledge"),
  setHidden: (id: number, hidden: boolean) =>
    request<KnowledgeRecord>("PUT", `/knowledge/${id}/hidden`, { hidden }),
  costs: () => request<Costs>("GET", "/costs"),
};

const MESSAGES: Record<string, string> = {
  bad_credentials: "כתובת האימייל או הסיסמה שגויים",
  bad_code: "הקוד שגוי",
  too_many_attempts: "יותר מדי ניסיונות כושלים. אפשר לנסות שוב מאוחר יותר",
  validation_error: "הפרטים שהוזנו אינם תקינים",
  overlapping_ranges: "יש שעות חופפות באותו יום",
  too_many_ranges: "יותר מדי טווחי שעות ביום אחד",
  conversation_closed: "השיחה כבר סגורה",
  not_found: "לא נמצא",
  forbidden: "אין לך הרשאה לפעולה הזו",
};

export function errorText(error: unknown): string {
  return (error instanceof ApiError && MESSAGES[error.code]) || "משהו השתבש. אפשר לנסות שוב";
}
