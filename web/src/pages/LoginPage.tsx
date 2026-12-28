import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "../auth";

export function LoginPage() {
  const { session, login } = useAuth();
  // pagina care a cerut login-ul (RequireLogin)
  const from: unknown = useLocation().state?.from;
  const [username, setUsername] = useState("user");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  if (session.status !== "anonymous") return <Navigate to={typeof from === "string" ? from : "/"} replace />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (sending) return;
    setError(null);
    setSending(true);
    try {
      await login(username, password);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unexpected error.");
      setSending(false);
    }
  }

  return (
    <>
      <h1>Log in</h1>
      <p>Development login: the users are predefined and share one password, set in the API configuration.</p>
      <form onSubmit={submit}>
        <label>
          User
          <select value={username} onChange={(event) => setUsername(event.target.value)}>
            <option>user</option>
            <option>user2</option>
            <option>admin</option>
          </select>
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {error && <p role="alert">{error}</p>}
        {/* aria-disabled: cu disabled, focusul tastaturii s-ar pierde dupa un login esuat */}
        <button type="submit" aria-disabled={sending}>
          {sending ? "Logging in…" : "Log in"}
        </button>
      </form>
    </>
  );
}
