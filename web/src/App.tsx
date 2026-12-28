import { Link, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./auth";
import { eventLists, eventPages } from "./events";
import { EventsPage } from "./pages/EventsPage";
import { HomePage } from "./pages/HomePage";
import { ImportRunsPage } from "./pages/ImportRunsPage";
import { LoginPage } from "./pages/LoginPage";
import { NewSubscriptionPage } from "./pages/NewSubscriptionPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { NotificationsPage } from "./pages/NotificationsPage";
import { SubscriptionPage } from "./pages/SubscriptionPage";
import { SubscriptionsPage } from "./pages/SubscriptionsPage";
import { UnsubscribePage } from "./pages/UnsubscribePage";
import { RequireLogin } from "./RequireLogin";

function Account() {
  const { session, logout, retry } = useAuth();
  const { pathname } = useLocation();
  if (session.status === "anonymous") {
    return (
      <div className="account">
        {session.notice && <span role="alert">{session.notice}</span>}
        {/* pe pagina de login, linkul ar pierde adresa la care se revine */}
        {pathname !== "/login" && <Link to="/login">Log in</Link>}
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
  const { session } = useAuth();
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
        {session.status !== "anonymous" && (
          <nav aria-label="Your account">
            <NavLink to="/subscriptions">Subscriptions</NavLink>
            <NavLink to="/notifications">Notifications</NavLink>
            {session.status === "ready" && session.me.roles.includes("Admin") && (
              <NavLink to="/admin/runs">Import runs</NavLink>
            )}
          </nav>
        )}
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
          <Route
            path="/subscriptions"
            element={
              <RequireLogin>
                <SubscriptionsPage />
              </RequireLogin>
            }
          />
          <Route
            path="/subscriptions/new"
            element={
              <RequireLogin>
                <NewSubscriptionPage />
              </RequireLogin>
            }
          />
          <Route
            path="/subscriptions/:id"
            element={
              <RequireLogin>
                <SubscriptionPage />
              </RequireLogin>
            }
          />
          <Route
            path="/notifications"
            element={
              <RequireLogin>
                <NotificationsPage />
              </RequireLogin>
            }
          />
          <Route
            path="/admin/runs"
            element={
              <RequireLogin role="Admin">
                <ImportRunsPage />
              </RequireLogin>
            }
          />
          <Route path="/unsubscribe" element={<UnsubscribePage />} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Routes>
      </main>
    </>
  );
}
