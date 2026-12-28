import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ApiError, getMatchingEvents, getSubscription, updateSubscription, type Subscription } from "../api";
import { useAuth } from "../auth";
import { EventsTable, Notes } from "../EventsTable";
import { LoadStatus } from "../LoadStatus";
import { PAGE_SIZE, Pager, usePage } from "../Pager";
import { SubscriptionActions } from "../SubscriptionActions";
import { SubscriptionForm } from "../SubscriptionForm";
import { apiFields, savedValues, subscriptionKinds, type FormValues } from "../subscriptions";
import { useApiData } from "../useApiData";
import { useIsOpen, useLock } from "../useLock";
import { useTitle } from "../useTitle";

function MatchingEvents({ subscription, revision }: { subscription: Subscription; revision: number }) {
  const { id, event_type: type, is_active: isActive } = subscription;
  const { view, matching } = subscriptionKinds[type];
  const page = usePage();
  const [selected, setSelected] = useState<string | null>(null);
  // revision: dupa o modificare lista este ceruta din nou
  const { result, shown, reload } = useApiData(`${id} ${page} ${revision}`, (token, signal) =>
    getMatchingEvents<unknown>(token, id, PAGE_SIZE, (page - 1) * PAGE_SIZE, signal),
  );

  return (
    <section aria-labelledby="matching">
      <h2 id="matching">Upcoming events that match</h2>
      {!isActive && <p>This subscription is inactive, so no emails are sent.</p>}
      <p>{matching}</p>
      <LoadStatus result={result} onRetry={reload} />
      {result.status === "ready" && (
        <p role="status">
          {result.data.total_events === 0
            ? "No event from today (UTC) on matches."
            : `${result.data.total_events} from today (UTC) on.`}
        </p>
      )}
      {shown !== null && (
        <>
          <EventsTable
            view={view}
            events={shown.events}
            selected={selected}
            isLoading={result.status === "loading"}
            onToggle={(event) => setSelected((current) => (current === event ? null : event))}
          />
          <Pager page={page} total={shown.total_events} />
          {shown.events.length > 0 && <Notes notes={view.notes} />}
        </>
      )}
    </section>
  );
}

function LoadedSubscription({ loaded }: { loaded: Subscription }) {
  const { withToken } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  // comun: raspunsurile a doua modificari simultane ar putea sosi in alta ordine
  const lock = useLock();
  const isOpen = useIsOpen();
  const [subscription, setSubscription] = useState(loaded);
  // dupa o salvare fara raspuns nu se stie ce valori are API-ul
  const isUncertain = useRef(false);
  const [revision, setRevision] = useState(0);
  const [message, setMessage] = useState(location.state?.created ? "Subscription created." : "");
  const { id, event_type: type, is_active: isActive } = subscription;
  const { label } = subscriptionKinds[type];
  useTitle(`${label} subscription`);

  useEffect(() => {
    // mesajul nu apare din nou la reincarcarea paginii
    if (location.state?.created) navigate(location.pathname + location.search, { replace: true, state: null });
  }, [location, navigate]);

  function show(saved: Subscription, text: string) {
    setSubscription(saved);
    setRevision((current) => current + 1);
    setMessage(text);
  }

  async function save(values: FormValues) {
    setMessage("");
    const before = apiFields(type, savedValues(subscription));
    const changes = Object.fromEntries(
      Object.entries(apiFields(type, values)).filter(
        ([name, value]) => isUncertain.current || value !== before[name],
      ),
    );
    if (Object.keys(changes).length === 0) {
      setMessage("Nothing to save: no field was changed.");
      return;
    }
    let saved: Subscription;
    try {
      saved = await withToken((token) => updateSubscription(token, id, changes));
    } catch (error) {
      if (error instanceof ApiError && error.status === null) isUncertain.current = true;
      throw error;
    }
    isUncertain.current = false;
    show(saved, "Changes saved.");
    // cu alte criterii, pagina a doua a listei poate sa nu mai existe
    if (isOpen.current) navigate(location.pathname, { replace: true });
    return savedValues(saved);
  }

  return (
    <>
      <h1>
        {label} subscription #{id}
      </h1>
      <p>
        Status: <strong>{isActive ? "active" : "inactive"}</strong>
      </p>
      <p role="status">{message}</p>
      <SubscriptionActions
        subscription={subscription}
        lock={lock}
        onStart={() => setMessage("")}
        onChanged={(saved) => show(saved, saved.is_active ? "Subscription activated." : "Subscription deactivated.")}
        onDeleted={() => {
          if (isOpen.current) navigate("/subscriptions", { replace: true, state: { deleted: id } });
        }}
      />
      <h2>Criteria</h2>
      <SubscriptionForm
        type={type}
        saved={savedValues(subscription)}
        submitLabel="Save"
        lock={lock}
        onSubmit={save}
      />
      <MatchingEvents subscription={subscription} revision={revision} />
    </>
  );
}

function SubscriptionById({ id }: { id: string }) {
  useTitle("Subscription");
  const { result, reload } = useApiData(id, (token, signal) => getSubscription(token, id, signal));
  if (result.status === "ready") return <LoadedSubscription loaded={result.data} />;
  // 422: ceva ce nu este un id, de exemplu /subscriptions/abc
  if (result.status === "failed" && (result.httpStatus === 404 || result.httpStatus === 422)) {
    return (
      <>
        <h1>Subscription not found</h1>
        <p>
          It does not exist, was deleted or belongs to another account. <Link to="/subscriptions">Subscriptions</Link>
        </p>
      </>
    );
  }
  return (
    <>
      <h1>Subscription</h1>
      <LoadStatus result={result} onRetry={reload} />
    </>
  );
}

export function SubscriptionPage() {
  const { id = "" } = useParams();
  // key: alt abonament inseamna o pagina noua, fara datele celui dinainte
  return <SubscriptionById key={id} id={id} />;
}
