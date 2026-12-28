import { Link, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import { HomePage } from "./pages/HomePage";
import { LoginPage } from "./pages/LoginPage";
import { NotFoundPage } from "./pages/NotFoundPage";

function Account() {
  const { session, logout, retry } = useAuth();
  if (session.status === "anonymous") {
    return (
      <div className="account">
        {session.notice && <span role="alert">{session.notice}</span>}
        <Link to="/login">Log in</Link>
      </div>
    );
  }

  // rolul este doar informativ: accesul il decide API-ul, la fiecare cerere
  const { me } = session.status === "ready" ? session : { me: null };
  return (
    <div className="account">
      {session.status === "loading" && <span role="status">Loading your account…</span>}
      {me && <span>{[me.email ?? "No email", ...me.roles].join(" · ")}</span>}
      {session.status === "failed" && (
        <>
          <span role="alert">{session.message}</span>
          <button type="button" onClick={retry}>
            Retry
          </button>
        </>
      )}
      <button type="button" onClick={logout}>
        Log out
      </button>
    </div>
  );
}

export function App() {
  return (
    <>
      <header>
        <Link to="/" className="brand">
          AstroAlert
        </Link>
        <Account />
      </header>
      <main>
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </>
  );
}
