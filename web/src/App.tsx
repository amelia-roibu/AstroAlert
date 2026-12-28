import { Link, NavLink, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth";
import { eventLists, eventPages } from "./events";
import { EventsPage } from "./pages/EventsPage";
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
        <nav aria-label="Events">
          {eventPages.map(({ path, title }) => (
            <NavLink key={path} to={path}>
              {title}
            </NavLink>
          ))}
        </nav>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<HomePage />} />
          {/* key: fiecare lista porneste cu starea ei, nu cu a celei dinainte */}
          <Route path={eventLists.neo.path} element={<EventsPage key="neo" list={eventLists.neo} />} />
          <Route
            path={eventLists.solarEclipses.path}
            element={<EventsPage key="solar" list={eventLists.solarEclipses} />}
          />
          <Route
            path={eventLists.lunarEclipses.path}
            element={<EventsPage key="lunar" list={eventLists.lunarEclipses} />}
          />
          <Route
            path={eventLists.meteorShowers.path}
            element={<EventsPage key="showers" list={eventLists.meteorShowers} />}
          />
          <Route
            path={eventLists.solarFlares.path}
            element={<EventsPage key="flares" list={eventLists.solarFlares} />}
          />
          <Route path={eventLists.cmes.path} element={<EventsPage key="cmes" list={eventLists.cmes} />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </>
  );
}
