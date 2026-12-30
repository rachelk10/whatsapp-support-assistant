import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { errorText, staff, type InquiryStatus, type Labels, type SenderRole } from "./api";

/** Lists refresh on their own this often. The real alert is the email. */
export const REFRESH_MS = 30_000;

const DATE_TIME = new Intl.DateTimeFormat("he-IL", {
  timeZone: "Asia/Jerusalem",
  day: "2-digit",
  month: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
});

/** Stored in UTC, shown in Israel time. */
export function dateTime(value: string): string {
  return DATE_TIME.format(new Date(value));
}

export const STATUS_LABELS: Record<InquiryStatus, string> = {
  new: "חדשה",
  in_progress: "בטיפול",
  waiting_customer: "ממתינה ללקוחה",
  done: "טופלה",
  cancelled_by_customer: "בוטלה על ידי הלקוחה",
  closed_no_response: "נסגרה ללא מענה",
};

/** The statuses the secretary sets. The system sets the others. */
export const SECRETARY_STATUSES: InquiryStatus[] = [
  "in_progress",
  "waiting_customer",
  "done",
  "closed_no_response",
];

export const ROLE_LABELS: Record<SenderRole, string> = {
  customer: "לקוחה",
  bot: "בוט",
  secretary: "מזכירה",
  system: "מערכת",
};

export const NO_NAME = "ללא שם";

const LabelsContext = createContext<Labels | undefined>(undefined);

export function LabelsProvider({
  children,
  load = staff.labels,
}: {
  children: ReactNode;
  load?: () => Promise<Labels>;
}) {
  const [labels, setLabels] = useState<Labels>();
  useEffect(() => {
    load()
      .then(setLabels)
      .catch(() => undefined);
  }, [load]);
  return <LabelsContext.Provider value={labels}>{children}</LabelsContext.Provider>;
}

/** Hebrew names from the server, with the raw name while they load. */
export function useLabels() {
  const labels = useContext(LabelsContext);
  return {
    type: (name: string) => labels?.types[name] ?? name,
    reason: (name: string | null) => (name ? (labels?.reasons[name] ?? name) : ""),
    field: (name: string) => labels?.fields[name] ?? name,
    value: (field: string, value: unknown): string => {
      if (Array.isArray(value)) return value.map((v) => labels?.values[field]?.[v] ?? v).join(", ");
      const text = String(value);
      return labels?.values[field]?.[text] ?? text;
    },
  };
}

/** Loads data, refreshes it every REFRESH_MS, and keeps the last error in Hebrew. */
export function useLoad<T>(load: () => Promise<T>, refreshMs: number | null = REFRESH_MS) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    try {
      setData(await load());
      setError("");
    } catch (e) {
      setError(errorText(e));
    }
  }, [load]);
  useEffect(() => {
    void reload();
    if (refreshMs === null) return;
    const timer = setInterval(() => void reload(), refreshMs);
    return () => clearInterval(timer);
  }, [reload, refreshMs]);
  return { data, error, setError, reload };
}

export function ErrorLine({ text }: { text: string }) {
  return text ? (
    <p className="error" role="alert">
      {text}
    </p>
  ) : null;
}
