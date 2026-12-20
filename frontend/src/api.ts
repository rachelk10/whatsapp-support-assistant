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

const MESSAGES: Record<string, string> = {
  bad_credentials: "כתובת האימייל או הסיסמה שגויים",
  bad_code: "הקוד שגוי",
  too_many_attempts: "יותר מדי ניסיונות כושלים. אפשר לנסות שוב מאוחר יותר",
  validation_error: "הפרטים שהוזנו אינם תקינים",
};

export function errorText(error: unknown): string {
  return (error instanceof ApiError && MESSAGES[error.code]) || "משהו השתבש. אפשר לנסות שוב";
}
