// cele cinci tipuri de abonamente: criteriile (cu numele din API) si evenimentele fiecaruia

import type { ReactNode } from "react";
import type { Subscription, SubscriptionFields, SubscriptionType } from "./api";
import { anyEclipse, eventLists, type EventView, type Filter } from "./events";

/** The values of the form fields, as text; an empty text means that the criterion is not set. */
export type FormValues = Record<string, string>;

interface SubscriptionKind {
  label: string;
  isReminder: boolean;
  criteria: (values: FormValues) => Filter[];
  // any: tipul evenimentelor depinde de abonament si este stiut abia la rulare
  view: EventView<any>;
  /** What the list of matching events means for this type. */
  matching: string;
}

export const REMINDER_DAYS: Filter = {
  name: "remind_days_before",
  label: "Days before the event",
  type: "integer",
  min: 1,
  max: 60,
  defaultValue: () => "7",
};

const ECLIPSE_SUBTYPES: Record<string, string[]> = {
  solar: ["total", "annular", "hybrid", "partial"],
  lunar: ["total", "partial", "penumbral"],
  "": ["total", "annular", "hybrid", "partial", "penumbral"],
};

const PUBLISHED_LATE =
  "NASA publishes these events after they start, so this list is usually empty. " +
  "An email is sent when a new event that matches is found, unless it started more than 72 hours ago.";
const REMINDED =
  "One email is sent for each event, exactly the chosen number of days before its date (UTC). " +
  "Events that are already that close may get no email.";

export const subscriptionKinds: Record<SubscriptionType, SubscriptionKind> = {
  NEO: {
    label: "Asteroids",
    isReminder: false,
    criteria: () => [
      { name: "max_distance_km", label: "Maximum distance (km)", type: "number", min: 0 },
      { name: "min_diameter_km", label: "Minimum diameter (km)", type: "number", min: 0 },
      { name: "hazardous_only", label: "Potentially hazardous only", type: "checkbox" },
    ],
    view: eventLists.neo,
    matching:
      "These approaches are already known. You get an email only for approaches that are found " +
      "after the subscription was created.",
  },
  ECLIPSE: {
    label: "Eclipses",
    isReminder: true,
    criteria: ({ eclipse_type = "" }) => [
      { name: "eclipse_type", label: "Solar or lunar", type: "select", options: ["solar", "lunar"] },
      { name: "eclipse_subtype", label: "Type", type: "select", options: ECLIPSE_SUBTYPES[eclipse_type] },
      { name: "min_magnitude", label: "Minimum magnitude", type: "number" },
      { name: "visibility_region", label: "Visible from", type: "text", placeholder: "Europe" },
    ],
    view: anyEclipse,
    matching: REMINDED,
  },
  METEOR_SHOWER: {
    label: "Meteor showers",
    isReminder: true,
    criteria: () => [{ name: "min_zhr", label: "Minimum ZHR", type: "integer", min: 0 }],
    view: eventLists.meteorShowers,
    matching: REMINDED,
  },
  SOLAR_FLARE: {
    label: "Solar flares",
    isReminder: false,
    criteria: () => [{ name: "min_flare_class", label: "Minimum class", type: "text", placeholder: "M1.5" }],
    view: eventLists.solarFlares,
    matching: PUBLISHED_LATE,
  },
  CME: {
    label: "CMEs",
    isReminder: false,
    criteria: () => [{ name: "min_cme_speed_km_s", label: "Minimum speed (km/s)", type: "number", min: 0 }],
    view: eventLists.cmes,
    matching: `${PUBLISHED_LATE} The email can wait for a complete impact model, up to 24 hours after the CME started.`,
  },
};

export const subscriptionTypes = Object.keys(subscriptionKinds) as SubscriptionType[];

/** All fields of the form for a type, with the values chosen so far. */
export function formFields(type: SubscriptionType, values: FormValues): Filter[] {
  const { isReminder, criteria } = subscriptionKinds[type];
  return isReminder ? [...criteria(values), REMINDER_DAYS] : criteria(values);
}

export function emptyValues(type: SubscriptionType): FormValues {
  return Object.fromEntries(formFields(type, {}).map(({ name, defaultValue }) => [name, defaultValue?.() ?? ""]));
}

export function savedValues(subscription: Subscription): FormValues {
  const saved = subscription as unknown as SubscriptionFields;
  return Object.fromEntries(
    formFields(subscription.event_type, {}).map(({ name }) => {
      const value = saved[name];
      // hazardous_only: false inseamna acelasi lucru cu un criteriu nesetat
      return [name, value === null || value === undefined || value === false ? "" : String(value)];
    }),
  );
}

/** The values with the types that the API requires; an empty field becomes null. */
export function apiFields(type: SubscriptionType, values: FormValues): SubscriptionFields {
  return Object.fromEntries(
    formFields(type, values).map(({ name, type: kind }) => {
      const text = (values[name] ?? "").trim();
      if (text === "") return [name, null];
      if (kind === "checkbox") return [name, true];
      return [name, kind === "number" || kind === "integer" ? Number(text) : text];
    }),
  );
}

export function describeCriteria(subscription: Subscription): ReactNode {
  const values = savedValues(subscription);
  const set = subscriptionKinds[subscription.event_type].criteria(values).filter(({ name }) => values[name] !== "");
  if (set.length === 0) return "All events";
  return set.map(({ name, label, type }) => (
    <div key={name}>{type === "checkbox" ? label : `${label}: ${values[name]}`}</div>
  ));
}

export function describeEmail({ remind_days_before: days }: Subscription): string {
  if (days === null) return "When a new event is found";
  return days === 1 ? "1 day before" : `${days} days before`;
}
