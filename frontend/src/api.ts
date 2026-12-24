export type AuthState = "ok" | "mfa_required" | "mfa_setup_required";

export interface Me {
  id: number;
  name: string;
  email: string;
  role: "owner" | "secretary";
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

async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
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
};

const MESSAGES: Record<string, string> = {
  bad_credentials: "כתובת האימייל או הסיסמה שגויים",
  bad_code: "הקוד שגוי",
  too_many_attempts: "יותר מדי ניסיונות כושלים. אפשר לנסות שוב מאוחר יותר",
  validation_error: "הפרטים שהוזנו אינם תקינים",
};

export function errorText(error: unknown): string {
  return (error instanceof ApiError && MESSAGES[error.code]) || "משהו השתבש. אפשר לנסות שוב";
}
