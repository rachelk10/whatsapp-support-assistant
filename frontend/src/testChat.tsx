import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  errorText,
  testChat,
  type Chat,
  type ChatMessage,
  type Clock,
  type TestCustomer,
} from "./api";

const REFRESH_MS = 1000;

const ROLE_LABELS: Record<ChatMessage["sender_role"], string> = {
  customer: "לקוחה",
  bot: "בוט",
  secretary: "מזכירה",
  system: "מערכת",
};

const STATUS_LABELS: Record<string, string> = {
  pending: "ממתינה לעיבוד",
  processing: "בעיבוד",
  done: "טופלה",
  skipped: "נשמרה בלי מענה",
  failed: "העיבוד נכשל",
  queued: "בתור לשליחה",
  sending: "בשליחה",
  sent: "נשלחה",
  cancelled: "בוטלה",
};

/** The test chat: write as a customer or as the secretary and see what the bot decided. */
export function TestChat() {
  const [customers, setCustomers] = useState<TestCustomer[]>([]);
  const [customerId, setCustomerId] = useState<number>();
  const [chat, setChat] = useState<Chat>();
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState(false);

  const loadCustomers = useCallback(async () => {
    try {
      const list = await testChat.customers();
      setCustomers(list);
      setCustomerId((current) => current ?? list[0]?.id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setUnavailable(true);
      else setError(errorText(e));
    }
  }, []);

  const loadChat = useCallback(async () => {
    if (customerId === undefined) return;
    try {
      setChat(await testChat.get(customerId));
      setError("");
    } catch (e) {
      setError(errorText(e));
    }
  }, [customerId]);

  useEffect(() => void loadCustomers(), [loadCustomers]);
  useEffect(() => {
    void loadChat();
    const timer = setInterval(() => void loadChat(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [loadChat]);

  async function act(action: () => Promise<unknown>) {
    try {
      await action();
      await loadChat();
    } catch (e) {
      setError(errorText(e));
    }
  }

  if (unavailable) return <p>צ'אט הבדיקה אינו זמין בסביבה הזו.</p>;

  const conversation = chat?.conversation;
  const open = conversation?.status === "active";
  return (
    <section className="test-chat">
      <h1>צ'אט בדיקה</h1>
      <ClockControl />
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="toolbar">
        <label>
          לקוחה
          <select
            value={customerId ?? ""}
            onChange={(event) => setCustomerId(Number(event.target.value))}
          >
            {customers.map((customer) => (
              <option key={customer.id} value={customer.id}>
                {customer.name} ({customer.id})
              </option>
            ))}
          </select>
        </label>
        <TextForm
          label="לקוחה חדשה"
          button="יצירה"
          onSubmit={(name) =>
            act(async () => {
              const customer = await testChat.createCustomer(name);
              await loadCustomers();
              setCustomerId(customer.id);
            })
          }
        />
      </div>

      {customerId !== undefined && (
        <div className="chat-layout">
          <div className="chat">
            <ol className="messages">
              {chat?.messages.map((message) => (
                <MessageItem key={message.id} message={message} />
              ))}
              {chat?.bot_typing && <li className="message bot typing">מקלידה...</li>}
              {chat && chat.messages.length === 0 && <li className="empty">אין עדיין הודעות</li>}
            </ol>
            <TextForm
              label="הודעה כלקוחה"
              button="שליחה"
              onSubmit={(text) => act(() => testChat.sendAsCustomer(customerId, text))}
            />
            <TextForm
              label="הודעה כמזכירה (הבוט יוצא מהשיחה)"
              button="שליחה כמזכירה"
              onSubmit={(text) => act(() => testChat.sendAsSecretary(customerId, text))}
            />
          </div>

          <aside className="state">
            <h2>מצב השיחה</h2>
            {conversation ? (
              <dl>
                <dt>מספר שיחה</dt>
                <dd>{conversation.id}</dd>
                <dt>סטטוס</dt>
                <dd>{open ? "פתוחה" : "סגורה"}</dd>
                <dt>בטיפול המזכירה</dt>
                <dd>{conversation.human_handling ? "כן" : "לא"}</dd>
                <dt>ממתינה למזכירה</dt>
                <dd>{conversation.awaiting_human ? "כן" : "לא"}</dd>
                <dt>שם מאושר</dt>
                <dd>{chat?.customer.display_name ?? "אין"}</dd>
                <dt>בקשה בתהליך</dt>
                <dd>{conversation.current_flow ?? "אין"}</dd>
                <dt>שלב</dt>
                <dd>{conversation.step ?? "אין"}</dd>
                <dt>פרטים חסרים</dt>
                <dd>{conversation.missing_fields.join(", ") || "אין"}</dd>
              </dl>
            ) : (
              <p>אין שיחה</p>
            )}
            <div className="buttons">
              <button disabled={!open} onClick={() => void act(() => testChat.takeOver(customerId))}>
                אני מטפלת
              </button>
              <button
                disabled={!open}
                onClick={() => void act(() => testChat.returnToBot(customerId))}
              >
                החזרה לבוט
              </button>
              <button
                className="secondary"
                disabled={!open}
                onClick={() => void act(() => testChat.reset(customerId))}
              >
                שיחה חדשה
              </button>
            </div>

            {conversation && Object.keys(conversation.collected_data).length > 0 && (
              <details>
                <summary>מה נאסף בשיחה</summary>
                {/* Codes, not translated: this view is for checking the bot. */}
                <pre dir="ltr">{JSON.stringify(conversation.collected_data, null, 2)}</pre>
              </details>
            )}

            <h2>פניות שנוצרו</h2>
            {chat?.inquiries.length ? (
              <ul className="inquiries">
                {chat.inquiries.map((inquiry) => (
                  <li key={inquiry.id} className={inquiry.priority}>
                    #{inquiry.id} {inquiry.type} · {inquiry.status}
                    {inquiry.priority === "urgent" && " · דחופה"}
                    {inquiry.handoff_reason && ` · ${inquiry.handoff_reason}`}
                    {!inquiry.is_complete && ` · חלקית (${inquiry.partial_reason ?? ""})`}
                    {inquiry.updated_after_creation && " · עודכנה אחרי שנוצרה"}
                    {inquiry.summary && <pre className="inquiry-summary">{inquiry.summary}</pre>}
                  </li>
                ))}
              </ul>
            ) : (
              <p>אין פניות</p>
            )}
          </aside>
        </div>
      )}
    </section>
  );
}

function MessageItem({ message }: { message: ChatMessage }) {
  const status = message.processing_status ?? message.delivery_status;
  const debug = message.metadata;
  const hasDebug = message.sender_role === "bot" && Object.keys(debug).length > 0;
  return (
    <li className={`message ${message.sender_role} ${status ?? ""}`}>
      <div className="meta">
        {ROLE_LABELS[message.sender_role]} ·{" "}
        {new Date(message.created_at).toLocaleTimeString("he-IL")}
        {status && ` · ${STATUS_LABELS[status] ?? status}`}
      </div>
      <div className="text">{message.text}</div>
      {hasDebug && (
        <details>
          <summary>מה הבוט החליט</summary>
          {/* Codes, not translated: this view is for checking the bot. */}
          <pre dir="ltr">{JSON.stringify(debug, null, 2)}</pre>
        </details>
      )}
    </li>
  );
}

function TextForm({
  label,
  button,
  onSubmit,
}: {
  label: string;
  button: string;
  onSubmit: (text: string) => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    setBusy(true);
    try {
      await onSubmit(text.trim());
      setText("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="text-form" onSubmit={(event) => void submit(event)}>
      <label>
        {label}
        <input value={text} onChange={(event) => setText(event.target.value)} maxLength={4096} />
      </label>
      <button type="submit" disabled={busy || !text.trim()}>
        {button}
      </button>
    </form>
  );
}

const MODE_TEXT: Record<Clock["bot_mode"], string> = {
  active: "הבוט פעיל",
  secretary_available: "המזכירה זמינה, הבוט לא עונה",
  closed: "סגור, הבוט לא שולח",
};

/** Mock time for testing bot hours, exceptions and Shabbat. Only the hours rules see it. */
function ClockControl() {
  const [clock, setClock] = useState<Clock>();
  const [value, setValue] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setClock(await testChat.clock());
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  async function set(now: string | null) {
    try {
      setClock(await testChat.setClock(now));
      setError("");
    } catch (e) {
      setError(errorText(e));
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (value) void set(value);
  }

  if (!clock) return error ? <p className="error">{error}</p> : null;
  const shown = new Intl.DateTimeFormat("he-IL", {
    timeZone: "Asia/Jerusalem",
    weekday: "long",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(clock.now));
  return (
    <form className="text-form clock" onSubmit={submit}>
      <span>
        {clock.mocked ? "זמן מדומה" : "שעון אמיתי"}: <strong>{shown}</strong> ·{" "}
        {MODE_TEXT[clock.bot_mode]}
      </span>
      <label>
        זמן לבדיקה (שעון ישראל)
        <input type="datetime-local" value={value} onChange={(e) => setValue(e.target.value)} />
      </label>
      <button type="submit" disabled={!value}>
        הזזת השעון
      </button>
      {clock.mocked && (
        <button type="button" className="plain" onClick={() => void set(null)}>
          חזרה לשעון האמיתי
        </button>
      )}
      {error && <span className="error">{error}</span>}
    </form>
  );
}
