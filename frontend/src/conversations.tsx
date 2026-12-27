import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { errorText, staff, type Message, type MistakeCategory } from "./api";
import { ErrorLine, NO_NAME, ROLE_LABELS, STATUS_LABELS, dateTime, useLabels, useLoad } from "./common";

const MISTAKES: Record<MistakeCategory, string> = {
  wrong_info: "מידע שגוי",
  tone: "ניסוח או טון לא מתאים",
  missed_handoff: "היה צריך להעביר אליי",
  unneeded_handoff: "העביר אליי בלי צורך",
  wrong_field: "רשם פרט לא נכון",
  other: "אחר",
};

/** The customer wrote and nobody answered yet, the longest wait first. */
export function WaitingList() {
  const { data, error } = useLoad(staff.waiting);
  return (
    <section>
      <h1>שיחות ממתינות</h1>
      <p className="hint">שיחות שהלקוחה כתבה בהן ועוד לא קיבלה מענה, מהוותיקה לחדשה.</p>
      <ErrorLine text={error} />
      {data && data.length === 0 && <p className="empty">אין שיחות ממתינות.</p>}
      <ul className="cards">
        {data?.map((w) => (
          <li key={w.conversation_id} className="card">
            <Link to={`/conversations/${w.conversation_id}`} className="card-link">
              <div className="card-head">
                <strong>{w.customer.name ?? NO_NAME}</strong>
                {w.human_handling && <span className="badge">בטיפול המזכירה</span>}
              </div>
              <div className="meta">
                {w.customer.phone && `${w.customer.phone} · `}ממתינה מאז {dateTime(w.waiting_since)}
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function ConversationView() {
  const id = Number(useParams().id);
  const labels = useLabels();
  const load = useCallback(() => staff.conversation(id), [id]);
  const { data: conversation, error, setError, reload } = useLoad(load);
  const [older, setOlder] = useState<Message[]>([]);
  const [hasOlder, setHasOlder] = useState<boolean>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    // Another conversation: the older messages loaded belong to the previous one.
    setOlder([]);
    setHasOlder(undefined);
  }, [id]);

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
      await reload();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function loadOlder() {
    const first = older[0] ?? conversation?.messages[0];
    if (!first) return;
    try {
      const page = await staff.conversation(id, first.id);
      setOlder([...page.messages, ...older]);
      setHasOlder(page.has_more);
    } catch (e) {
      setError(errorText(e));
    }
  }

  if (!conversation) return error ? <ErrorLine text={error} /> : <p>טוען...</p>;

  const open = conversation.status === "active";
  const more = hasOlder ?? conversation.has_more;
  const known = new Set(conversation.messages.map((m) => m.id));
  const messages = [...older.filter((m) => !known.has(m.id)), ...conversation.messages];

  return (
    <section>
      <h1>שיחה עם {conversation.customer.name ?? NO_NAME}</h1>
      {conversation.customer.phone && <p className="meta">{conversation.customer.phone}</p>}
      <ErrorLine text={error} />
      <div className="chat-layout">
        <div className="chat">
          {more && (
            <button className="plain" onClick={() => void loadOlder()}>
              הודעות קודמות
            </button>
          )}
          <ul className="messages tall">
            {messages.map((m) => (
              <MessageItem key={m.id} message={m} onReported={reload} />
            ))}
          </ul>
          <p className="hint">עונים ללקוחה מאפליקציית הוואטסאפ. הודעה שלך שם מעבירה את השיחה לטיפולך.</p>
        </div>
        <aside className="state">
          <h2>מצב השיחה</h2>
          <p>
            {!open
              ? "השיחה סגורה."
              : conversation.human_handling && !conversation.handoff_pending
                ? "בטיפול המזכירה. הבוט לא עונה בשיחה הזו."
                : conversation.handoff_pending
                  ? "הבוט העביר אלייך את הפנייה, ועד שתעני הוא ממשיך ללוות את הלקוחה."
                  : "הבוט עונה בשיחה הזו."}
          </p>
          {open && (
            <div className="buttons">
              {(!conversation.human_handling || conversation.handoff_pending) && (
                <button disabled={busy} onClick={() => void act(() => staff.setHandling(id, true))}>
                  אני מטפלת
                </button>
              )}
              {conversation.human_handling && (
                <button
                  className="secondary"
                  disabled={busy}
                  onClick={() => void act(() => staff.setHandling(id, false))}
                >
                  החזרה לבוט
                </button>
              )}
            </div>
          )}
          <h2>פניות מהשיחה</h2>
          {conversation.inquiries.length === 0 ? (
            <p className="empty">אין פניות.</p>
          ) : (
            <ul className="inquiries">
              {conversation.inquiries.map((i) => (
                <li key={i.id} className={i.priority === "urgent" ? "urgent" : undefined}>
                  <Link to={`/inquiries/${i.id}`}>
                    {labels.type(i.type)} · {STATUS_LABELS[i.status]}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </aside>
      </div>
    </section>
  );
}

function MessageItem({ message, onReported }: { message: Message; onReported: () => void }) {
  const [reporting, setReporting] = useState(false);
  const [category, setCategory] = useState<MistakeCategory>("wrong_info");
  const [comment, setComment] = useState("");
  const [error, setError] = useState("");

  async function report(event: FormEvent) {
    event.preventDefault();
    try {
      await staff.reportMistake(message.id, category, comment);
      setReporting(false);
      onReported();
    } catch (e) {
      setError(errorText(e));
    }
  }

  const classes = ["message", message.sender_role];
  if (message.not_sent) classes.push("failed");
  return (
    <li className={classes.join(" ")}>
      <div className="meta">
        {ROLE_LABELS[message.sender_role]} · {dateTime(message.created_at)}
        {message.not_sent && <strong className="error"> · לא נשלחה</strong>}
        {message.queued && " · ממתינה לשליחה"}
      </div>
      {/* React escapes the text: a customer's message is never HTML. */}
      <div className="text">{message.text ?? `[${message.type}]`}</div>
      {message.sender_role === "bot" &&
        (message.mistake_reported ? (
          <div className="meta">דווח שהבוט טעה</div>
        ) : reporting ? (
          <form className="mistake" onSubmit={report}>
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value as MistakeCategory)}
            >
              {Object.entries(MISTAKES).map(([value, text]) => (
                <option key={value} value={value}>
                  {text}
                </option>
              ))}
            </select>
            <input
              value={comment}
              maxLength={1000}
              placeholder="מה היה צריך להיות (לא חובה)"
              onChange={(e) => setComment(e.target.value)}
            />
            <div className="row">
              <button type="submit">דיווח</button>
              <button type="button" className="plain" onClick={() => setReporting(false)}>
                ביטול
              </button>
            </div>
            <ErrorLine text={error} />
          </form>
        ) : (
          <button className="link" onClick={() => setReporting(true)}>
            הבוט טעה
          </button>
        ))}
    </li>
  );
}
