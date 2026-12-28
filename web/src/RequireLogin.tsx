import { useEffect, useRef, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useAuth } from "./auth";
import { useTitle } from "./useTitle";

function NoAccess({ role }: { role: string }) {
  useTitle("No access");
  return (
    <>
      <h1>No access</h1>
      <p>This page needs the {role} role, which your account does not have.</p>
    </>
  );
}

/** Only for the interface: the API checks the token at every request. */
export function RequireLogin({ role, children }: { role?: string; children: ReactNode }) {
  const { session } = useAuth();
  const { pathname, search } = useLocation();
  const wasLoggedIn = useRef(false);
  useEffect(() => {
    if (session.status !== "anonymous") wasLoggedIn.current = true;
  }, [session.status]);

  // starea contului (incarcare, eroare, Retry) este aratata in antet
  if (session.status === "loading") return null;
  if (session.status === "failed") return <p>This page needs your account, which could not be loaded.</p>;
  if (session.status === "ready") {
    if (role === undefined || session.me.roles.includes(role)) return children;
    return <NoAccess role={role} />;
  }
  // dupa login, utilizatorul revine aici; nu si dupa un logout cerut (fara notice), cand poate urma alt cont
  const isLogout = wasLoggedIn.current && session.notice === undefined;
  return <Navigate to="/login" replace state={isLogout ? null : { from: pathname + search }} />;
}
