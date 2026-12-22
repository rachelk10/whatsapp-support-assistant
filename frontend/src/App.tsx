import { useCallback, useEffect, useState } from "react";
import { api, ApiError, errorText, type Me } from "./api";
import { CodeForm, LoginForm, MfaSetupForm } from "./auth";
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

  return (
    <main className={me?.state === "ok" && me.role === "owner" ? "wide" : undefined}>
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
      {me?.state === "ok" && (
        <section>
          <h1>שלום, {me.name}</h1>
          <p>{me.role === "owner" ? "בעלת העסק" : "מזכירה"}</p>
        </section>
      )}
      {me?.state === "ok" && me.role === "owner" && <TestChat />}
      {me && (
        <button className="secondary" onClick={() => void logout()}>
          יציאה
        </button>
      )}
    </main>
  );
}
