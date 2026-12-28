import { useEffect, useRef, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "./auth";

/** Only for the interface: the API checks the token at every request. */
export function RequireLogin({ children }: { children: ReactNode }) {
  const { session } = useAuth();
  const { pathname, search } = useLocation();
  const wasLoggedIn = useRef(false);
  useEffect(() => {
    if (session.status !== "anonymous") wasLoggedIn.current = true;
  }, [session.status]);

  // starea contului (incarcare, eroare, Retry) este aratata in antet
  if (session.status === "loading") return null;
  if (session.status === "failed") return <p>This page needs your account, which could not be loaded.</p>;
  if (session.status === "ready") return children;
  // dupa login, utilizatorul revine aici; nu si dupa un logout cerut (fara notice), cand poate urma alt cont
  const isLogout = wasLoggedIn.current && session.notice === undefined;
  return <Navigate to="/login" replace state={isLogout ? null : { from: pathname + search }} />;
}
