import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  errorText,
  owner,
  staff,
  type BotSettings,
  type BotStatus,
  type ScheduleException,
  type WorkRange,
} from "./api";
import { ErrorLine, useLoad } from "./common";

// Sunday first, as in Israel. The server counts as Python: Monday is 0, Sunday is 6.
const WEEK: [number, string][] = [
  [6, "ראשון"],
  [0, "שני"],
  [1, "שלישי"],
  [2, "רביעי"],
  [3, "חמישי"],
  [4, "שישי"],
  [5, "שבת"],
];

const MODE_TEXT: Record<BotStatus["mode"], string> = {
  active: "הבוט עונה ללקוחות עכשיו",
  secretary_available: "המזכירה זמינה עכשיו, והבוט לא עונה",
  closed: "סגור (שבת או חג): הבוט לא שולח הודעות",
};

const REASON_TEXT: Record<string, string> = {
  closed: "חריג סגור",
  secretary_off: "חריג: המזכירה לא זמינה",
  manual_switch: "המתג 'המזכירה לא זמינה היום'",
  work_hours: "בתוך שעות העבודה",
  outside_work_hours: "מחוץ לשעות העבודה",
};

const short = (time: string | null) => (time ? time.slice(0, 5) : "");

export function Settings({ isOwner }: { isOwner: boolean }) {
  return (
    <section>
      <h1>הגדרות</h1>
      <BotStatusCard />
      <WorkHoursEditor />
      <Exceptions />
      {isOwner && (
        <>
          <AlertSettings />
          <Costs />
          <Knowledge />
        </>
      )}
    </section>
  );
}

export function BotStatusCard() {
  const { data: status, error, setError, reload } = useLoad(staff.botStatus);
  const [busy, setBusy] = useState(false);

  async function toggle() {
    if (!status) return;
    setBusy(true);
    try {
      await staff.setSecretaryOff(!status.secretary_off_today);
      await reload();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel">
      <h2>מצב הבוט</h2>
      <ErrorLine text={error} />
      {status && (
        <>
          <p>
            <strong>{MODE_TEXT[status.mode]}</strong> ({REASON_TEXT[status.reason] ?? status.reason})
          </p>
          {status.secretary_returns && status.mode !== "secretary_available" && (
            <p className="hint">המזכירה חוזרת לעבודה {status.secretary_returns}.</p>
          )}
          <label className="switch">
            <input
              type="checkbox"
              checked={status.secretary_off_today}
              disabled={busy}
              onChange={() => void toggle()}
            />
            המזכירה לא זמינה היום (הבוט עונה עד סוף היום)
          </label>
        </>
      )}
    </div>
  );
}

function WorkHoursEditor() {
  const [ranges, setRanges] = useState<WorkRange[]>();
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    staff
      .workHours()
      .then((rows) =>
        setRanges(
          rows.map((r) => ({ ...r, start_time: short(r.start_time), end_time: short(r.end_time) })),
        ),
      )
      .catch((e) => setError(errorText(e)));
  }, []);

  function change(index: number, values: Partial<WorkRange>) {
    setSaved(false);
    setRanges((current) => current?.map((r, i) => (i === index ? { ...r, ...values } : r)));
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!ranges) return;
    try {
      await staff.setWorkHours(ranges);
      setError("");
      setSaved(true);
    } catch (e) {
      setError(errorText(e));
    }
  }

  if (!ranges) return <ErrorLine text={error} />;
  return (
    <form className="panel" onSubmit={save}>
      <h2>שעות העבודה של המזכירה</h2>
      <p className="hint">מחוץ לשעות האלה הבוט עונה. יום בלי שעות הוא יום שהבוט עונה בו כל היום.</p>
      {WEEK.map(([weekday, name]) => (
        <div key={weekday} className="day">
          <strong>{name}</strong>
          {ranges.map(
            (r, index) =>
              r.weekday === weekday && (
                <span key={index} className="range">
                  <input
                    type="time"
                    required
                    aria-label={`${name}: התחלה`}
                    value={r.start_time}
                    onChange={(e) => change(index, { start_time: e.target.value })}
                  />
                  –
                  <input
                    type="time"
                    required
                    aria-label={`${name}: סיום`}
                    value={r.end_time}
                    onChange={(e) => change(index, { end_time: e.target.value })}
                  />
                  <button
                    type="button"
                    className="plain"
                    aria-label="הסרה"
                    onClick={() => {
                      setSaved(false);
                      setRanges(ranges.filter((_, i) => i !== index));
                    }}
                  >
                    ✕
                  </button>
                </span>
              ),
          )}
          <button
            type="button"
            className="plain"
            onClick={() => {
              setSaved(false);
              setRanges([...ranges, { weekday, start_time: "09:00", end_time: "17:00" }]);
            }}
          >
            + שעות
          </button>
        </div>
      ))}
      <ErrorLine text={error} />
      <button type="submit">שמירת השעות</button>
      {saved && <p className="hint">נשמר.</p>}
    </form>
  );
}

const EMPTY: ScheduleException = {
  date_from: "",
  date_to: "",
  time_from: null,
  time_to: null,
  mode: "closed",
  note: "",
};

function Exceptions() {
  const { data: rows, error, setError, reload } = useLoad(staff.exceptions, null);
  const [form, setForm] = useState<ScheduleException>(EMPTY);
  const [withTimes, setWithTimes] = useState(false);

  async function add(event: FormEvent) {
    event.preventDefault();
    try {
      await staff.addException({
        ...form,
        date_to: form.date_to || form.date_from,
        time_from: withTimes ? form.time_from || null : null,
        time_to: withTimes ? form.time_to || null : null,
      });
      setForm(EMPTY);
      setWithTimes(false);
      await reload();
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function remove(id: number) {
    try {
      await staff.removeException(id);
      await reload();
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <div className="panel">
      <h2>חריגים: שבתות, חגים וחופשות</h2>
      <p className="hint">
        "סגור": הבוט לא שולח הודעות, וההודעות מטופלות כשהסגירה נגמרת. "המזכירה לא זמינה":
        הבוט עונה גם בשעות העבודה. עם שעות, החריג רציף: למשל משישי 16:00 עד שבת 17:30.
      </p>
      <ErrorLine text={error} />
      {rows && rows.length === 0 && <p className="empty">אין חריגים קרובים.</p>}
      <ul className="exceptions">
        {rows?.map((row) => (
          <li key={row.id}>
            <span>
              <strong>{row.mode === "closed" ? "סגור" : "המזכירה לא זמינה"}</strong> ·{" "}
              {describe(row)}
              {row.note && ` · ${row.note}`}
            </span>
            <button className="plain" onClick={() => void remove(row.id!)}>
              מחיקה
            </button>
          </li>
        ))}
      </ul>
      <form className="exception-form" onSubmit={add}>
        <label>
          סוג
          <select
            value={form.mode}
            onChange={(e) => setForm({ ...form, mode: e.target.value as ScheduleException["mode"] })}
          >
            <option value="closed">סגור (שבת, חג)</option>
            <option value="secretary_off">המזכירה לא זמינה (חופשה)</option>
          </select>
        </label>
        <label>
          מתאריך
          <input
            type="date"
            required
            value={form.date_from}
            onChange={(e) => setForm({ ...form, date_from: e.target.value })}
          />
        </label>
        <label>
          עד תאריך
          <input
            type="date"
            value={form.date_to}
            min={form.date_from}
            onChange={(e) => setForm({ ...form, date_to: e.target.value })}
          />
        </label>
        <label className="switch">
          <input
            type="checkbox"
            checked={withTimes}
            onChange={(e) => setWithTimes(e.target.checked)}
          />
          לא ימים שלמים
        </label>
        {withTimes && (
          <>
            <label>
              משעה (ביום הראשון)
              <input
                type="time"
                value={form.time_from ?? ""}
                onChange={(e) => setForm({ ...form, time_from: e.target.value })}
              />
            </label>
            <label>
              עד שעה (ביום האחרון)
              <input
                type="time"
                value={form.time_to ?? ""}
                onChange={(e) => setForm({ ...form, time_to: e.target.value })}
              />
            </label>
          </>
        )}
        <label>
          הערה
          <input
            value={form.note ?? ""}
            maxLength={200}
            placeholder="למשל: שבת פרשת וישב"
            onChange={(e) => setForm({ ...form, note: e.target.value })}
          />
        </label>
        <button type="submit">הוספת חריג</button>
      </form>
    </div>
  );
}

function dayText(value: string): string {
  const [year, month, day] = value.split("-");
  return `${day}.${month}.${year.slice(2)}`;
}

function describe(row: ScheduleException): string {
  const from = `${dayText(row.date_from)}${row.time_from ? ` ${short(row.time_from)}` : ""}`;
  const to = `${dayText(row.date_to)}${row.time_to ? ` ${short(row.time_to)}` : ""}`;
  return from === to ? from : `${from} עד ${to}`;
}

function AlertSettings() {
  const [form, setForm] = useState<BotSettings>();
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    owner
      .settings()
      .then(setForm)
      .catch((e) => setError(errorText(e)));
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!form) return;
    try {
      setForm(await owner.setSettings(form));
      setError("");
      setSaved(true);
    } catch (e) {
      setError(errorText(e));
    }
  }

  if (!form) return <ErrorLine text={error} />;
  const change = (values: Partial<BotSettings>) => {
    setSaved(false);
    setForm({ ...form, ...values });
  };
  return (
    <form className="panel" onSubmit={save}>
      <h2>התראות במייל</h2>
      <label>
        מייל לפניות דחופות ולסיכום היומי
        <input
          type="email"
          dir="ltr"
          value={form.alert_email}
          onChange={(e) => change({ alert_email: e.target.value })}
        />
      </label>
      <label>
        מייל להתראות על תקלות
        <input
          type="email"
          dir="ltr"
          value={form.admin_email}
          onChange={(e) => change({ admin_email: e.target.value })}
        />
      </label>
      <label>
        שעת הסיכום היומי (בימי עבודה)
        <input
          type="time"
          required
          value={form.daily_summary_time}
          onChange={(e) => change({ daily_summary_time: e.target.value })}
        />
      </label>
      <ErrorLine text={error} />
      <button type="submit">שמירה</button>
      {saved && <p className="hint">נשמר.</p>}
    </form>
  );
}

function Costs() {
  const { data } = useLoad(owner.costs, null);
  if (!data) return null;
  return (
    <div className="panel">
      <h2>עלות מודל השפה החודש</h2>
      <p>
        ${Number(data.month_cost).toFixed(2)} מתוך תקרה של ${Number(data.monthly_cap).toFixed(2)}
      </p>
    </div>
  );
}

function Knowledge() {
  const load = useCallback(() => owner.knowledge(), []);
  const { data: records, error, setError, reload } = useLoad(load, null);

  async function setHidden(id: number, hidden: boolean) {
    try {
      await owner.setHidden(id, hidden);
      await reload();
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <div className="panel">
      <h2>מאגר הידע</h2>
      <p className="hint">
        התוכן והאישור שלו נמצאים בקבצים של המאגר. כאן אפשר להוריד רשומה מהבוט מיד, ולהחזיר אותה.
      </p>
      <ErrorLine text={error} />
      <ul className="knowledge">
        {records?.map((r) => (
          <li key={r.id} className={r.in_use ? undefined : "off"}>
            <details>
              <summary>
                <strong>{r.title}</strong>
                {r.is_dummy && <span className="badge">דמה</span>}
                {r.status === "draft" && <span className="badge">טיוטה</span>}
                {r.hidden && <span className="badge">מוסתרת</span>}
                {!r.in_use && !r.hidden && r.status !== "draft" && (
                  <span className="badge">לא בתוקף עכשיו</span>
                )}
              </summary>
              <p className="summary">{r.content}</p>
            </details>
            <button className="plain" onClick={() => void setHidden(r.id, !r.hidden)}>
              {r.hidden ? "החזרה לבוט" : "הסתרה מהבוט"}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
