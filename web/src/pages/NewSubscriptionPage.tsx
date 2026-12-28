import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { createSubscription, type SubscriptionType } from "../api";
import { useAuth } from "../auth";
import { SubscriptionForm } from "../SubscriptionForm";
import { apiFields, emptyValues, subscriptionKinds, subscriptionTypes, type FormValues } from "../subscriptions";
import { useIsOpen, useLock } from "../useLock";
import { useTitle } from "../useTitle";

export function NewSubscriptionPage() {
  useTitle("New subscription");
  const { withToken } = useAuth();
  const navigate = useNavigate();
  const [type, setType] = useState<SubscriptionType | "">("");
  const lock = useLock();
  const isOpen = useIsOpen();

  async function create(eventType: SubscriptionType, values: FormValues) {
    const fields = { event_type: eventType, ...apiFields(eventType, values) };
    const { id } = await withToken((token) => createSubscription(token, fields));
    // replace: "inapoi" nu redeschide formularul deja trimis
    if (isOpen.current) navigate(`/subscriptions/${id}`, { replace: true, state: { created: true } });
  }

  return (
    <>
      <h1>New subscription</h1>
      <p>All criteria are optional. Without criteria you get emails about all events of the chosen type.</p>
      <label className="choice">
        Events
        {/* in timpul salvarii alt tip ar inlocui formularul, impreuna cu raspunsul lui */}
        <select
          value={type}
          disabled={lock.isBusy}
          onChange={(event) => setType(event.target.value as SubscriptionType | "")}
        >
          <option value="" disabled>
            choose…
          </option>
          {subscriptionTypes.map((value) => (
            <option key={value} value={value}>
              {subscriptionKinds[value].label}
            </option>
          ))}
        </select>
      </label>
      {type !== "" && (
        // key: alt tip inseamna alte criterii, deci un formular nou
        <SubscriptionForm
          key={type}
          type={type}
          saved={emptyValues(type)}
          submitLabel="Create"
          lock={lock}
          onSubmit={(values) => create(type, values)}
        />
      )}
    </>
  );
}
