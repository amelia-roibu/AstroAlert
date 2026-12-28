import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { getSubscriptions, type Subscription } from "../api";
import { LoadStatus } from "../LoadStatus";
import { PAGE_SIZE, Pager, usePage } from "../Pager";
import { SubscriptionActions } from "../SubscriptionActions";
import { describeCriteria, describeEmail, subscriptionKinds } from "../subscriptions";
import { useApiData } from "../useApiData";
import { useLock } from "../useLock";
import { useTitle } from "../useTitle";

interface Message {
  text: string;
  /** After a deletion: the button that had the focus disappears together with its row. */
  takesFocus: boolean;
}

function deletedMessage(id: unknown): Message | null {
  return typeof id === "number" ? { text: `Subscription #${id} was deleted.`, takesFocus: true } : null;
}

export function SubscriptionsPage() {
  useTitle("Subscriptions");
  const page = usePage();
  const { result, shown, reload } = useApiData(String(page), (token, signal) =>
    getSubscriptions(token, PAGE_SIZE, (page - 1) * PAGE_SIZE, signal),
  );
  const location = useLocation();
  const navigate = useNavigate();
  const [message, setMessage] = useState(() => deletedMessage(location.state?.deleted));
  const lock = useLock();
  const messageLine = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (message?.takesFocus) messageLine.current?.focus();
  }, [message]);

  useEffect(() => {
    // sters de pe pagina abonamentului; mesajul nu apare din nou la reincarcare
    if (location.state?.deleted) navigate(location.pathname + location.search, { replace: true, state: null });
  }, [location, navigate]);

  function showChanged(saved: Subscription) {
    setMessage({
      text: `Subscription #${saved.id} was ${saved.is_active ? "activated" : "deactivated"}.`,
      takesFocus: false,
    });
    // lista este ceruta din nou: intre timp utilizatorul poate fi deja pe alta pagina a ei
    reload();
  }

  return (
    <>
      <h1>Subscriptions</h1>
      <p>Each active subscription sends you emails about the events that match its criteria.</p>
      <p>
        <Link to="/subscriptions/new">New subscription</Link>
      </p>
      <p ref={messageLine} role="status" tabIndex={-1}>
        {message?.text}
      </p>
      <LoadStatus result={result} onRetry={reload} />
      {shown?.total_subscriptions === 0 && <p>You have no subscriptions yet.</p>}
      {shown !== null && shown.subscriptions.length > 0 && (
        <div
          className="table"
          role="region"
          aria-label="Subscriptions"
          tabIndex={0}
          aria-busy={result.status === "loading"}
        >
          <table>
            <thead>
              <tr>
                <th scope="col">Events</th>
                <th scope="col">Criteria</th>
                <th scope="col">Email</th>
                <th scope="col">Status</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {shown.subscriptions.map((subscription) => (
                <tr key={subscription.id}>
                  <th scope="row">
                    <Link to={`/subscriptions/${subscription.id}`}>
                      {subscriptionKinds[subscription.event_type].label} #{subscription.id}
                    </Link>
                  </th>
                  <td>{describeCriteria(subscription)}</td>
                  <td>{describeEmail(subscription)}</td>
                  <td>{subscription.is_active ? "Active" : "Inactive"}</td>
                  <td>
                    <Link to={`/subscriptions/${subscription.id}`}>Edit</Link>
                    <SubscriptionActions
                      subscription={subscription}
                      lock={lock}
                      onStart={() => setMessage(null)}
                      onChanged={showChanged}
                      onDeleted={() => {
                        setMessage(deletedMessage(subscription.id));
                        reload();
                      }}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {shown !== null && <Pager page={page} total={shown.total_subscriptions} />}
    </>
  );
}
