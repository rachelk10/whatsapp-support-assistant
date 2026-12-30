import { useCallback, useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { api, ApiError, demo, errorText, staff, type Me } from "./api";
import { CodeForm, LoginForm, MfaSetupForm } from "./auth";
import { LabelsProvider, useLoad } from "./common";
import { ConversationView, WaitingList } from "./conversations";
import { DemoChat, DemoInquiry } from "./demo";
import { InquiryDetails, InquiryList } from "./inquiries";
import { Settings } from "./settings";
import { TestChat } from "./testChat";

export function App() {
  // undefined while loading, null when logged out.
  const [me, setMe] = useState<Me | null>();
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setError("");
    try {
      setMe(await api.me());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setMe(null);
      else setError(errorText(e));
    }
  }, []);

  useEffect(() => void load(), [load]);

  async function logout() {
    try {
      await api.logout();
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) {
        setError(errorText(e));
        return;
      }
    }
    setError("");
    setMe(null);
  }

  // The address stays as it is during login, so a link from an email opens its page after.
  if (me?.state === "ok") {
    if (me.role === "demo") return <DemoShell me={me} onLogout={() => void logout()} />;
    return <Shell me={me} onLogout={() => void logout()} />;
  }
  return (
    <main>
      {error && (
        <p className="error" role="alert">
          {error} <button onClick={() => void load()}>ניסיון נוסף</button>
        </p>
      )}
      {me === undefined && !error && <p>טוען...</p>}
      {me === null && <LoginForm onDone={load} />}
      {me?.state === "mfa_required" && (
        <CodeForm title="אימות דו-שלבי" submit={api.mfaVerify} onDone={setMe} />
      )}
      {me?.state === "mfa_setup_required" && <MfaSetupForm onDone={setMe} />}
      {me && (
        <button className="secondary" onClick={() => void logout()}>
          יציאה
        </button>
      )}
    </main>
  );
}

const BOT_BADGE = {
  active: "הבוט עונה",
  secretary_available: "המזכירה זמינה",
  closed: "סגור",
};

function Shell({ me, onLogout }: { me: Me; onLogout: () => void }) {
  const isOwner = me.role === "owner";
  const { data: status } = useLoad(staff.botStatus);
  return (
    <LabelsProvider>
      <header className="top">
        <nav>
          <NavLink to="/inquiries">פניות</NavLink>
          <NavLink to="/waiting">ממתינות</NavLink>
          <NavLink to="/settings">הגדרות</NavLink>
          {isOwner && <NavLink to="/test-chat">צ'אט בדיקה</NavLink>}
          {isOwner && <NavLink to="/demo">הדגמה</NavLink>}
        </nav>
        <div className="who">
          {status && <span className={`badge bot-${status.mode}`}>{BOT_BADGE[status.mode]}</span>}
          <span>{me.name}</span>
          <button className="plain" onClick={onLogout}>
            יציאה
          </button>
        </div>
      </header>
      <main className="wide">
        <Routes>
          <Route path="/" element={<Navigate to="/inquiries" replace />} />
          <Route path="/inquiries" element={<InquiryList />} />
          <Route path="/inquiries/:id" element={<InquiryDetails />} />
          <Route path="/conversations/:id" element={<ConversationView />} />
          <Route path="/waiting" element={<WaitingList />} />
          <Route path="/settings" element={<Settings isOwner={isOwner} />} />
          {isOwner && <Route path="/test-chat" element={<TestChat />} />}
          {isOwner && <Route path="/demo" element={<DemoChat />} />}
          {isOwner && <Route path="/demo/inquiries/:id" element={<DemoInquiry />} />}
          <Route path="*" element={<Navigate to="/inquiries" replace />} />
        </Routes>
      </main>
    </LabelsProvider>
  );
}

/** The demo user sees only the demo: no lists, settings or test chat. */
function DemoShell({ me, onLogout }: { me: Me; onLogout: () => void }) {
  return (
    <LabelsProvider load={demo.labels}>
      <header className="top">
        <nav>
          <NavLink to="/demo" end>
            הדגמה
          </NavLink>
        </nav>
        <div className="who">
          <span>{me.name}</span>
          <button className="plain" onClick={onLogout}>
            יציאה
          </button>
        </div>
      </header>
      <main className="wide">
        <Routes>
          <Route path="/demo" element={<DemoChat />} />
          <Route path="/demo/inquiries/:id" element={<DemoInquiry />} />
          <Route path="*" element={<Navigate to="/demo" replace />} />
        </Routes>
      </main>
    </LabelsProvider>
  );
}
