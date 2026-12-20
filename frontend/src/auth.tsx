import { QRCodeSVG } from "qrcode.react";
import { useState, type FormEvent, type ReactNode } from "react";
import { api, errorText, type Me, type MfaSetup } from "./api";

/** Runs one request at a time and keeps its error text. */
function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return { busy, error, run };
}

function ErrorText({ text }: { text: string }) {
  return text ? (
    <p className="error" role="alert">
      {text}
    </p>
  ) : null;
}

export function LoginForm({ onDone }: { onDone: () => Promise<void> }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();

  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      await api.login(email, password);
      await onDone();
    });
  }

  return (
    <form onSubmit={submit}>
      <h1>כניסה</h1>
      <label>
        אימייל
        <input
          type="email"
          dir="ltr"
          autoComplete="username"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
      </label>
      <label>
        סיסמה
        <input
          type="password"
          dir="ltr"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      <ErrorText text={error} />
      <button disabled={busy}>כניסה</button>
    </form>
  );
}

interface CodeFormProps {
  title: string;
  children?: ReactNode;
  submit: (code: string) => Promise<Me>;
  onDone: (me: Me) => void;
}

export function CodeForm({ title, children, submit, onDone }: CodeFormProps) {
  const [code, setCode] = useState("");
  const { busy, error, run } = useAction();

  function onSubmit(event: FormEvent) {
    event.preventDefault();
    void run(async () => onDone(await submit(code)));
  }

  return (
    <form onSubmit={onSubmit}>
      <h1>{title}</h1>
      {children}
      <label>
        הקוד מאפליקציית האימות
        <input
          dir="ltr"
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9]{6}"
          maxLength={6}
          required
          value={code}
          onChange={(e) => setCode(e.target.value)}
        />
      </label>
      <ErrorText text={error} />
      <button disabled={busy}>אישור</button>
    </form>
  );
}

export function MfaSetupForm({ onDone }: { onDone: (me: Me) => void }) {
  const [setup, setSetup] = useState<MfaSetup>();
  const { busy, error, run } = useAction();

  if (!setup) {
    // Started by a click, because each call replaces the previous secret.
    return (
      <section>
        <h1>הגדרת אימות דו-שלבי</h1>
        <p>כדי להמשיך צריך לחבר אפליקציית אימות בטלפון.</p>
        <ErrorText text={error} />
        <button disabled={busy} onClick={() => void run(async () => setSetup(await api.mfaSetup()))}>
          התחלה
        </button>
      </section>
    );
  }

  return (
    <CodeForm title="הגדרת אימות דו-שלבי" submit={api.mfaEnable} onDone={onDone}>
      <p>יש לסרוק את הקוד באפליקציית האימות, או להקליד את המפתח ידנית.</p>
      <QRCodeSVG value={setup.otpauth_uri} size={200} marginSize={4} className="qr" />
      <code dir="ltr">{setup.secret}</code>
    </CodeForm>
  );
}
