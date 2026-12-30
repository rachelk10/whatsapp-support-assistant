import { useCallback, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { errorText, staff, type Inquiry, type InquiryStatus, type Priority } from "./api";
import {
  ErrorLine,
  NO_NAME,
  SECRETARY_STATUSES,
  STATUS_LABELS,
  dateTime,
  useLabels,
  useLoad,
} from "./common";

const OPEN: InquiryStatus[] = ["new", "in_progress", "waiting_customer"];

/** Open urgent inquiries first. Filters are in the address, so a refresh keeps them. */
export function InquiryList() {
  const [params, setParams] = useSearchParams();
  const labels = useLabels();
  const view = params.get("view") ?? "open";
  const priority = (params.get("priority") as Priority | null) ?? undefined;
  const q = params.get("q") ?? "";
  const page = Number(params.get("page") ?? "1");
  const [search, setSearch] = useState(q);

  const load = useCallback(() => {
    const status: InquiryStatus[] =
      view === "open" ? OPEN : view === "all" ? [] : [view as InquiryStatus];
    return staff.inquiries({ status, priority, q, page });
  }, [view, priority, q, page]);
  const { data, error } = useLoad(load);

  function update(changes: Record<string, string | undefined>) {
    const next = new URLSearchParams(params);
    for (const [name, value] of Object.entries(changes)) {
      if (value) next.set(name, value);
      else next.delete(name);
    }
    if (!("page" in changes)) next.delete("page");
    setParams(next);
  }

  function submitSearch(event: FormEvent) {
    event.preventDefault();
    update({ q: search.trim() || undefined });
  }

  const pages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1;

  return (
    <section>
      <h1>פניות</h1>
      <div className="toolbar">
        <label>
          סטטוס
          <select value={view} onChange={(e) => update({ view: e.target.value })}>
            <option value="open">פתוחות</option>
            <option value="all">הכול</option>
            {Object.entries(STATUS_LABELS).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
        </label>
        <label>
          עדיפות
          <select
            value={priority ?? ""}
            onChange={(e) => update({ priority: e.target.value || undefined })}
          >
            <option value="">הכול</option>
            <option value="urgent">דחוף</option>
            <option value="normal">רגיל</option>
          </select>
        </label>
        <form className="text-form search" onSubmit={submitSearch}>
          <label>
            חיפוש לפי שם או טלפון
            <input type="search" value={search} onChange={(e) => setSearch(e.target.value)} />
          </label>
          <button type="submit">חיפוש</button>
        </form>
      </div>
      <ErrorLine text={error} />
      {data && data.items.length === 0 && <p className="empty">אין פניות להצגה.</p>}
      <ul className="cards">
        {data?.items.map((item) => (
          <li key={item.id} className={item.priority === "urgent" ? "card urgent" : "card"}>
            <Link to={`/inquiries/${item.id}`} className="card-link">
              <div className="card-head">
                <strong>{labels.type(item.type)}</strong>
                {item.priority === "urgent" && <span className="badge urgent">דחוף</span>}
                {!item.is_complete && <span className="badge">חלקית</span>}
                {item.updated_after_creation && <span className="badge">עודכנה</span>}
                <span className="badge status">{STATUS_LABELS[item.status]}</span>
              </div>
              <div className="meta">
                {item.customer.name ?? NO_NAME}
                {item.customer.phone && ` · ${item.customer.phone}`} · {dateTime(item.created_at)}
              </div>
              {item.summary && <p className="summary">{firstLines(item.summary)}</p>}
            </Link>
          </li>
        ))}
      </ul>
      {pages > 1 && (
        <div className="pager">
          <button
            className="plain"
            disabled={page <= 1}
            onClick={() => update({ page: String(page - 1) })}
          >
            הקודם
          </button>
          <span>
            עמוד {page} מתוך {pages}
          </span>
          <button
            className="plain"
            disabled={page >= pages}
            onClick={() => update({ page: String(page + 1) })}
          >
            הבא
          </button>
        </div>
      )}
    </section>
  );
}

function firstLines(text: string): string {
  return text.split("\n").slice(0, 2).join("\n");
}

export function InquiryDetails() {
  const id = Number(useParams().id);
  const labels = useLabels();
  const load = useCallback(() => staff.inquiry(id), [id]);
  const { data: inquiry, error, setError, reload } = useLoad(load);
  const [note, setNote] = useState("");
  const [visible, setVisible] = useState<string>();
  const [busy, setBusy] = useState(false);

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

  async function addNote(event: FormEvent) {
    event.preventDefault();
    if (!note.trim()) return;
    await act(() => staff.addNote(id, note));
    setNote("");
  }

  async function saveVisible(event: FormEvent) {
    event.preventDefault();
    await act(() => staff.setVisibleStatus(id, visible ?? ""));
    setVisible(undefined);
  }

  if (!inquiry) return error ? <ErrorLine text={error} /> : <p>טוען...</p>;

  return (
    <section>
      <p>
        <Link to="/inquiries">→ לכל הפניות</Link>
      </p>
      <h1>
        {labels.type(inquiry.type)} · {inquiry.customer.name ?? NO_NAME}
      </h1>
      <ErrorLine text={error} />
      <div className="card-head">
        {inquiry.priority === "urgent" && <span className="badge urgent">דחוף</span>}
        {!inquiry.is_complete && <span className="badge">חלקית</span>}
        {inquiry.updated_after_creation && <span className="badge">עודכנה אחרי שנוצרה</span>}
        {inquiry.is_sensitive && <span className="badge">רגישה</span>}
      </div>
      <dl className="details">
        <dt>סטטוס</dt>
        <dd>
          <select
            value={inquiry.status}
            disabled={busy}
            onChange={(e) => void act(() => staff.setStatus(id, e.target.value as InquiryStatus))}
          >
            {!SECRETARY_STATUSES.includes(inquiry.status) && (
              <option value={inquiry.status} disabled>
                {STATUS_LABELS[inquiry.status]}
              </option>
            )}
            {SECRETARY_STATUSES.map((status) => (
              <option key={status} value={status}>
                {STATUS_LABELS[status]}
              </option>
            ))}
          </select>
        </dd>
        <dt>טלפון</dt>
        <dd>{inquiry.customer.phone ?? "—"}</dd>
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
        {inquiry.conversation_id && (
          <>
            <dt>שיחה</dt>
            <dd>
              <Link to={`/conversations/${inquiry.conversation_id}`}>לשיחה המלאה</Link>
            </dd>
          </>
        )}
      </dl>

      <InquiryFacts inquiry={inquiry} />

      <h2>מה הבוט רשאי לומר ללקוחה על הסטטוס</h2>
      <form className="text-form" onSubmit={saveVisible}>
        <label>
          <input
            value={visible ?? inquiry.customer_visible_status ?? ""}
            maxLength={300}
            placeholder="למשל: הפאה בצביעה"
            onChange={(e) => setVisible(e.target.value)}
          />
        </label>
        <button type="submit" disabled={busy || visible === undefined}>
          שמירה
        </button>
      </form>

      <h2>הערות פנימיות</h2>
      <p className="hint">הלקוחה לא רואה את ההערות.</p>
      <ul className="notes">
        {inquiry.notes.map((n) => (
          <li key={n.id}>
            <div className="meta">
              {n.author} · {dateTime(n.created_at)}
            </div>
            <div className="summary">{n.text}</div>
          </li>
        ))}
      </ul>
      <form onSubmit={addNote}>
        <label>
          הערה חדשה
          <textarea
            value={note}
            maxLength={2000}
            rows={3}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
        <button type="submit" disabled={busy || !note.trim()}>
          הוספת הערה
        </button>
      </form>
    </section>
  );
}

const MESSAGE_TYPES: Record<string, string> = {
  image: "תמונה",
  audio: "הודעה קולית",
  video: "סרטון",
  document: "קובץ",
  sticker: "מדבקה",
  location: "מיקום",
};

/** The bot summary, the collected and missing details, and her own words. */
export function InquiryFacts({ inquiry }: { inquiry: Inquiry }) {
  const labels = useLabels();
  const fields = Object.entries(inquiry.fields);
  return (
    <>
      {inquiry.other_open.length > 0 && (
        <p className="other-open">
          <strong>ללקוחה יש עוד {inquiry.other_open.length === 1 ? "פנייה פתוחה" : "פניות פתוחות"}: </strong>
          {inquiry.other_open
            .map((o) => labels.type(o.type) + (o.priority === "urgent" ? " (דחוף)" : ""))
            .join(", ")}
        </p>
      )}
      {inquiry.summary && (
        <>
          <h2>סיכום הבוט</h2>
          <p className="summary">{inquiry.summary}</p>
        </>
      )}

      <h2>פרטים שנאספו</h2>
      {fields.length === 0 ? (
        <p className="empty">לא נאספו פרטים.</p>
      ) : (
        <dl className="details">
          {fields.map(([name, value]) => (
            <div key={name} className="pair">
              <dt>{labels.field(name)}</dt>
              <dd className="summary">{labels.value(name, value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {inquiry.missing_fields.length > 0 && (
        <p>
          <strong>חסר: </strong>
          {inquiry.missing_fields.map(labels.field).join(", ")}
        </p>
      )}

      {inquiry.customer_messages.length > 0 && (
        <>
          <h2>מה הלקוחה כתבה</h2>
          <ul className="customer-words">
            {inquiry.customer_messages.map((m) => (
              <li key={m.id}>
                <div className="meta">{dateTime(m.created_at)}</div>
                <div className="summary">{m.text ?? `(${MESSAGE_TYPES[m.type] ?? "הודעה"})`}</div>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}
