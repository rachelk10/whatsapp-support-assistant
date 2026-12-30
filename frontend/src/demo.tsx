import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, demo, errorText, type BotMode, type DemoChat as Chat } from "./api";
import { ErrorLine, NO_NAME, dateTime, useLabels, useLoad } from "./common";
import { InquiryFacts } from "./inquiries";

/** Often enough that the bot's answer shows up a moment after it is sent. */
const REFRESH_MS = 2000;

const TIME = new Intl.DateTimeFormat("he-IL", {
  timeZone: "Asia/Jerusalem",
  hour: "2-digit",
  minute: "2-digit",
});

const SILENT: Partial<Record<BotMode, string>> = {
  secretary_available: "כרגע שעות העבודה של המזכירה, ולכן הבוט לא עונה. ההודעות נשמרות ומחכות לה.",
  closed: "כרגע זמן סגור (למשל שבת או חג), ולכן הבוט לא שולח הודעות.",
};

function newId(): string {
  return crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** Write to the bot as a customer would on WhatsApp, and see what reached the secretary. */
export function DemoChat() {
  const labels = useLabels();
  const [chat, setChat] = useState<Chat>();
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const bottom = useRef<HTMLLIElement>(null);

  const load = useCallback(async () => {
    try {
      setChat(await demo.chat());
      setError("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setUnavailable(true);
      else setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  const shown = chat ? chat.messages.length + (chat.bot_typing ? 1 : 0) : 0;
  // A block body: newer browsers return a Promise from scrollIntoView, and React would take
  // it for a cleanup function and crash the page.
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [shown]);

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      await load();
      return true;
    } catch (e) {
      setError(errorText(e));
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const message = text.trim();
    if (!message) return;
    if (await act(() => demo.send(message, newId()))) setText("");
  }

  function startOver() {
    if (window.confirm("להתחיל שיחה חדשה, כאילו כותבת לקוחה אחרת?")) {
      void act(demo.newConversation);
    }
  }

  if (unavailable) return <p>ההדגמה אינה זמינה בסביבה הזו.</p>;

  const silent = chat && SILENT[chat.bot_mode];
  return (
    <section className="demo">
      <div className="demo-intro">
        <h1>שיחה עם הבוט</h1>
        <p>
          כתבי לבוט כאילו את לקוחה שפונה בוואטסאפ: שאלה, הזמנת פאה, תיקון, תלונה. הבוט עונה תוך כמה
          שניות. בצד מופיע מה שהמזכירה מקבלת מהשיחה.
        </p>
      </div>
      <ErrorLine text={error} />
      {silent && <p className="demo-notice">{silent}</p>}

      <div className="demo-layout">
        <div className="demo-phone">
          <ol className="demo-messages">
            {chat?.messages.length === 0 && (
              <li className="demo-empty">אפשר להתחיל לכתוב, למשל: "שלום, אני מחפשת פאה"</li>
            )}
            {chat?.messages.map((m) => (
              <li key={m.id} className={`demo-bubble ${m.sender_role}`}>
                {m.sender_role === "secretary" && <div className="demo-from">המזכירה</div>}
                <div className="demo-text">{m.text}</div>
                <div className="demo-time">{TIME.format(new Date(m.created_at))}</div>
              </li>
            ))}
            {chat?.bot_typing && <li className="demo-bubble bot demo-typing">מקלידה...</li>}
            <li ref={bottom} aria-hidden className="demo-end" />
          </ol>
          <form className="demo-compose" onSubmit={(e) => void send(e)}>
            <input
              value={text}
              maxLength={4096}
              placeholder="הקלידי הודעה"
              aria-label="הודעה"
              onChange={(e) => setText(e.target.value)}
            />
            <button type="submit" disabled={busy || !text.trim()}>
              שליחה
            </button>
          </form>
          <button className="plain demo-restart" disabled={busy} onClick={startOver}>
            שיחה חדשה
          </button>
        </div>

        <aside className="demo-side">
          <h2>מה המזכירה קיבלה</h2>
          {chat?.inquiries.length ? (
            <ul className="demo-inquiries">
              {chat.inquiries.map((inquiry) => (
                <li key={inquiry.id}>
                  <Link to={`/demo/inquiries/${inquiry.id}`}>
                    <strong>{labels.type(inquiry.type)}</strong>
                    {inquiry.priority === "urgent" && <span className="badge urgent">דחוף</span>}
                    {!inquiry.is_complete && <span className="badge">חלקית</span>}
                    <span className="demo-when">{dateTime(inquiry.created_at)}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="hint">
              עדיין לא נוצרה פנייה. כשהבוט יאסוף את הפרטים, או יעביר את השיחה למזכירה, הפנייה תופיע
              כאן.
            </p>
          )}
        </aside>
      </div>
    </section>
  );
}

/** The inquiry as the secretary sees it, without the controls she uses to handle it. */
export function DemoInquiry() {
  const id = Number(useParams().id);
  const labels = useLabels();
  const load = useCallback(() => demo.inquiry(id), [id]);
  const { data: inquiry, error } = useLoad(load);

  return (
    <section>
      <p>
        <Link to="/demo">→ חזרה לשיחה</Link>
      </p>
      {!inquiry ? (
        error ? (
          <ErrorLine text={error} />
        ) : (
          <p>טוען...</p>
        )
      ) : (
        <>
          <h1>
            {labels.type(inquiry.type)} · {inquiry.customer.name ?? NO_NAME}
          </h1>
          <p className="hint">כך הפנייה מופיעה אצל המזכירה.</p>
          <div className="card-head">
            {inquiry.priority === "urgent" && <span className="badge urgent">דחוף</span>}
            {!inquiry.is_complete && <span className="badge">חלקית</span>}
            {inquiry.updated_after_creation && <span className="badge">עודכנה אחרי שנוצרה</span>}
          </div>
          <dl className="details">
            <dt>נוצרה</dt>
            <dd>{dateTime(inquiry.created_at)}</dd>
            {inquiry.handoff_reason &&
              labels.reason(inquiry.handoff_reason) !== labels.type(inquiry.type) && (
                <>
                  <dt>סיבת ההעברה</dt>
                  <dd>{labels.reason(inquiry.handoff_reason)}</dd>
                </>
              )}
            {inquiry.contact_for && (
              <>
                <dt>עבור</dt>
                <dd>{inquiry.contact_for}</dd>
              </>
            )}
          </dl>
          <InquiryFacts inquiry={inquiry} />
        </>
      )}
    </section>
  );
}
