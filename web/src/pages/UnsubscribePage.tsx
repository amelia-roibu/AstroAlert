import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { ApiError, unsubscribe } from "../api";
import { useLock } from "../useLock";
import { useTitle } from "../useTitle";

type State = "asking" | "done" | "rejected";

function Confirm({ token }: { token: string }) {
  const lock = useLock();
  const [state, setState] = useState<State>("asking");
  const [error, setError] = useState<string | null>(null);
  const answer = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    // butonul care avea focusul a disparut
    if (state !== "asking") answer.current?.focus();
  }, [state]);

  function confirm() {
    void lock.run(async () => {
      setError(null);
      try {
        await unsubscribe(token);
        setState("done");
      } catch (reason) {
        const status = reason instanceof ApiError ? reason.status : null;
        // 422: un token prea lung, deci tot un link gresit
        const message = reason instanceof Error ? reason.message : "Unexpected error.";
        setError(status === 422 ? "This unsubscribe link is not valid" : message);
        // acelasi link nu poate reusi mai tarziu
        if (status === 400 || status === 410 || status === 422) setState("rejected");
      }
    });
  }

  if (state === "done") {
    return (
      <p ref={answer} role="status" tabIndex={-1}>
        You are unsubscribed. This subscription will not send any more emails.
      </p>
    );
  }
  if (state === "rejected") {
    return (
      <p ref={answer} role="alert" tabIndex={-1}>
        {error}. <Link to="/subscriptions">Log in to manage your subscriptions</Link>.
      </p>
    );
  }
  return (
    <>
      <p>Do you want to stop the emails from this subscription?</p>
      <button type="button" aria-disabled={lock.isBusy} onClick={confirm}>
        {lock.isBusy ? "Please wait…" : "Unsubscribe"}
      </button>
      {error && (
        <div role="alert">
          <p>{error}</p>
          <p>You can safely try again.</p>
        </div>
      )}
    </>
  );
}

/** Opening the link changes nothing: some email programs open links by themselves. */
export function UnsubscribePage() {
  useTitle("Unsubscribe");
  const { hash } = useLocation();
  // dupa "#": browserul nu trimite token-ul niciunui server
  const token = new URLSearchParams(hash.slice(1)).get("token");
  return (
    <>
      <h1>Unsubscribe</h1>
      {/* key: alt link deschis in acelasi tab schimba doar partea de dupa "#" */}
      {token ? <Confirm key={token} token={token} /> : <p>This link is incomplete. Copy the whole link from the email.</p>}
    </>
  );
}
