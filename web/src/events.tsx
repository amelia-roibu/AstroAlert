// cele sase liste de evenimente: filtrele (cu numele din API), coloanele si detaliile fiecareia

import type { ReactNode } from "react";
import type { CmeEvent, EclipseEvent, MeteorShowerEvent, NeoEvent, SolarFlareEvent } from "./api";
import { formatDay, formatLocal, formatUtc, utcYear } from "./time";

export interface Filter {
  /** Name of the API parameter, also used in the page address. */
  name: string;
  label: string;
  type: "date" | "number" | "integer" | "text" | "checkbox" | "select";
  min?: number;
  max?: number;
  options?: string[];
  placeholder?: string;
  /** Sent when the page address has no value; the API requires the parameter. */
  defaultValue?: () => string;
}

export type Fact = [label: string, value: ReactNode];

/** How the events of a list are shown. */
export interface EventView<E> {
  title: string;
  eventId: (event: E) => string;
  name: (event: E) => string;
  columns: { label: string; value: (event: E) => ReactNode }[];
  details: (event: E) => Fact[];
  notes: string[];
}

/** A public list, with its own page. */
export interface EventList<E> extends EventView<E> {
  /** Address of the page. */
  path: string;
  intro: string;
  apiPath: string;
  filters: Filter[];
}

const UNKNOWN = "Unknown";
const SOLAR_MAGNITUDE = "Eclipse magnitude";
const DONKI_NOTE =
  "NASA DONKI is a research database. Official space weather forecasts come from the " +
  "NOAA Space Weather Prediction Center: https://www.swpc.noaa.gov";

const numberFormat = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const smallNumberFormat = new Intl.NumberFormat("en-GB", { maximumSignificantDigits: 3 });

function known(value: string | number | null, unit = ""): string {
  return value === null ? UNKNOWN : `${value}${unit}`;
}

function rounded(value: number | null, unit: string): string {
  return value === null ? UNKNOWN : `${numberFormat.format(value)}${unit}`;
}

/** Local time of the browser, with UTC next to it. */
export function Moment({ value }: { value: string | null }) {
  if (value === null) return UNKNOWN;
  return (
    <span className="moment">
      <span>{formatLocal(value)}</span> <span className="secondary">{formatUtc(value)}</span>
    </span>
  );
}

/** The catalogue uses TD, now about one minute ahead of UTC, so the local time is approximate. */
function EclipseMoment({ event }: { event: EclipseEvent }) {
  if (event.greatest_eclipse_td === null) return `${formatDay(event.event_date)}, time unknown`;
  const time = event.greatest_eclipse_td.slice(0, 8);
  const moment = `${event.event_date}T${time}`;
  return (
    <span className="moment">
      <span>≈ {formatLocal(moment)}</span> <span className="secondary">≈ {formatUtc(moment)}</span>{" "}
      <span className="secondary">
        {formatDay(event.event_date)}, {time} TD
      </span>
    </span>
  );
}

const dateRange: Filter[] = [
  { name: "start_date", label: "From (UTC date)", type: "date" },
  { name: "end_date", label: "To (UTC date, inclusive)", type: "date" },
];

const year: Filter = {
  name: "year",
  label: "Year",
  type: "integer",
  min: 2011,
  max: 2050,
  defaultValue: () => String(utcYear()),
};

const neo: EventList<NeoEvent> = {
  path: "/asteroids",
  title: "Asteroids",
  intro: "Close approaches of asteroids to Earth. Without dates: today and the next 7 days.",
  apiPath: "/api/neo",
  filters: [
    { name: "start_date", label: "From", type: "date" },
    { name: "end_date", label: "To (inclusive)", type: "date" },
    { name: "max_distance_km", label: "Maximum distance (km)", type: "number", min: 0 },
    { name: "min_diameter_km", label: "Minimum diameter (km)", type: "number", min: 0 },
    { name: "min_velocity_km_h", label: "Minimum velocity (km/h)", type: "number", min: 0 },
    { name: "hazardous_only", label: "Potentially hazardous only", type: "checkbox" },
  ],
  eventId: (event) => event.external_id,
  name: (event) => event.name,
  columns: [
    { label: "Close approach date", value: (event) => formatDay(event.close_approach_date) },
    { label: "Miss distance", value: (event) => rounded(event.miss_distance_km, " km") },
    {
      label: "Diameter, upper limit",
      value: (event) => `${smallNumberFormat.format(event.estimated_diameter_km)} km`,
    },
    { label: "Potentially hazardous", value: (event) => (event.is_potentially_hazardous ? "Yes" : "No") },
  ],
  details: (event) => [
    ["Approaching", event.orbiting_body],
    ["Relative velocity", rounded(event.relative_velocity_km_h, " km/h")],
    ["Asteroid id", event.id],
    ["Source", event.source],
  ],
  notes: [
    "The date comes from JPL, in a time scale about one minute ahead of UTC (TDB). The API has no time of day, " +
      "so the date is not converted to local time.",
    "The diameter is an upper limit estimated from the brightness, not a measured size.",
    '"Potentially hazardous" is a NASA classification, not a prediction of an impact.',
  ],
};

function solarDuration({ duration, eclipse_subtype }: EclipseEvent): Fact[] {
  // o eclipsa partiala nu are faza centrala, deci durata nu este o valoare lipsa
  if (duration === null && eclipse_subtype === "partial") return [];
  return [["Central duration", duration ?? "Unknown (NASA lists no central duration)"]];
}

function lunarDuration({ duration, eclipse_subtype }: EclipseEvent): Fact[] {
  // la eclipsele totale catalogul are doua valori: faza umbrala si totalitatea ("03h39m 01h40m")
  if (duration === null && eclipse_subtype === "penumbral") return [];
  const [umbral, totality] = (duration ?? "").split(" ");
  const facts: Fact[] = [["Umbral phase duration", umbral || UNKNOWN]];
  if (eclipse_subtype === "total") facts.push(["Totality duration", totality || UNKNOWN]);
  return facts;
}

function eclipses(
  kind: "solar" | "lunar",
  subtypes: string[],
  magnitude: string,
  duration: (event: EclipseEvent) => Fact[],
): EventList<EclipseEvent> {
  return {
    path: `/${kind}-eclipses`,
    title: kind === "solar" ? "Solar eclipses" : "Lunar eclipses",
    intro: `The ${kind} eclipses of one year, from the NASA catalogues for 2011–2050.`,
    apiPath: `/api/eclipses/${kind}`,
    filters: [
      year,
      { name: "eclipse_subtype", label: "Type", type: "select", options: subtypes },
      { name: "min_magnitude", label: "Minimum magnitude", type: "number" },
      { name: "max_magnitude", label: "Maximum magnitude", type: "number" },
      { name: "saros_number", label: "Saros series", type: "integer", min: 1 },
      { name: "visibility_region", label: "Visible from", type: "text", placeholder: "Europe" },
    ],
    eventId: (event) => event.id,
    name: (event) => event.name,
    columns: [
      { label: "Greatest eclipse", value: (event) => <EclipseMoment event={event} /> },
      { label: "Type", value: (event) => event.eclipse_subtype },
      { label: magnitude, value: (event) => known(event.magnitude) },
    ],
    details: (event) => [
      ["Visible from", known(event.visibility_regions)],
      ...duration(event),
      ["Saros series", known(event.saros_number)],
      ["Source", event.source],
    ],
    notes: [
      "NASA lists the time in Terrestrial Dynamical Time (TD), now a little more than one minute ahead of UTC. " +
        "The local and UTC times marked with ≈ ignore this difference.",
      "The year is the year of the TD date.",
    ],
  };
}

const meteorShowers: EventList<MeteorShowerEvent> = {
  path: "/meteor-showers",
  title: "Meteor showers",
  intro: "The nine main meteor showers of one year.",
  apiPath: "/api/meteor-showers",
  filters: [year, { name: "min_zhr", label: "Minimum ZHR", type: "integer", min: 0 }],
  eventId: (event) => event.id,
  name: (event) => event.name,
  columns: [
    { label: "Nominal predicted maximum", value: (event) => <Moment value={event.peak_at} /> },
    { label: "Typical ZHR", value: (event) => event.zhr },
  ],
  details: (event) => [
    ["Active", `${formatDay(event.activity_start)} to ${formatDay(event.activity_end)}`],
    ["Radiant", `right ascension ${event.radiant_ra_deg}°, declination ${event.radiant_dec_deg}°`],
    ["Speed", `${event.velocity_km_s} km/s`],
    ["Solar longitude of the maximum (J2000)", `${event.peak_solar_longitude_deg}°`],
    ["IAU code and number", `${event.shower_code}, ${event.iau_number}`],
    ["Source", `${event.source}, ${event.dataset_edition}`],
  ],
  notes: [
    "The maximum is calculated from the solar longitude published by the IMO. The real one can be earlier or later.",
    "The zenithal hourly rate (ZHR) assumes a dark sky with the radiant overhead. The number you see is usually lower.",
  ],
};

const solarFlares: EventList<SolarFlareEvent> = {
  path: "/solar-flares",
  title: "Solar flares",
  intro: "Solar flares by start date. Without dates: the last 30 days.",
  apiPath: "/api/solar-flares",
  filters: [...dateRange, { name: "min_class", label: "Minimum class", type: "text", placeholder: "M1.5" }],
  eventId: (event) => event.id,
  name: (event) => event.name,
  columns: [
    { label: "Start", value: (event) => <Moment value={event.begin_time} /> },
    { label: "Class", value: (event) => event.class_type },
  ],
  details: (event) => [
    ["Peak", <Moment value={event.peak_time} />],
    ["End", <Moment value={event.end_time} />],
    ["Active region", event.active_region === null ? UNKNOWN : `AR ${event.active_region}`],
    ["DONKI id", event.id],
    ["Source", event.source],
  ],
  notes: [DONKI_NOTE],
};

// formularile din emailuri (app/mail/templates.py), mai scurte; explicatia este in note
const EARTH_IMPACT: Record<string, string> = {
  not_modeled: "Not modeled",
  incomplete: "No complete model result",
  none_or_little: "Little or no impact predicted",
  minor_impact: "Minor impact predicted",
  glancing_blow: "Glancing blow predicted",
  impact: "Impact predicted",
};

function simulation(event: CmeEvent): Fact[] {
  // fara o simulare completa nu exista una aleasa, deci nici valori necunoscute ale ei
  if (event.earth_impact_simulation_id === null) return [];
  return [
    ["Simulation", event.earth_impact_simulation_id],
    ["Simulation distance", known(event.earth_impact_simulation_au, " au")],
    ["Simulation feature", known(event.earth_impact_feature_code)],
    ["Simulation completed", <Moment value={event.earth_impact_model_completion_time} />],
  ];
}

const cmes: EventList<CmeEvent> = {
  path: "/cmes",
  title: "CMEs",
  intro: "Coronal mass ejections by start date. Without dates: the last 30 days.",
  apiPath: "/api/cmes",
  filters: [...dateRange, { name: "min_speed_km_s", label: "Minimum speed (km/s)", type: "number", min: 0 }],
  eventId: (event) => event.id,
  name: (event) => event.name,
  columns: [
    { label: "Start", value: (event) => <Moment value={event.start_time} /> },
    { label: "Speed", value: (event) => rounded(event.speed_km_s, " km/s") },
    { label: "Predicted effect at Earth", value: (event) => EARTH_IMPACT[event.earth_impact] ?? UNKNOWN },
  ],
  details: (event) => [
    // fara impact prezis nu exista o ora de sosire care sa fie necunoscuta
    ...(event.earth_impact === "none_or_little"
      ? []
      : [["Estimated arrival at Earth", <Moment value={event.earth_arrival_time} />] satisfies Fact]),
    ["Half angle", known(event.half_angle_deg, "°")],
    ["Type (SCORE)", known(event.cme_type)],
    ["Analysis feature", known(event.analysis_feature_code)],
    ["Analysis submitted", <Moment value={event.analysis_submission_time} />],
    ...simulation(event),
    ["DONKI id", event.id],
    ["Source", event.source],
  ],
  notes: [
    "Any predicted effect or arrival time is a WSA-ENLIL model estimate, not an official forecast. " +
      "It can change when NASA revises its analysis.",
    '"Not modeled" and "No complete model result" do not mean that an impact is ruled out.',
    "CMEs without a speed are hidden when a minimum speed is set.",
    DONKI_NOTE,
  ],
};

export const eventLists = {
  neo,
  solarEclipses: eclipses("solar", ["total", "annular", "hybrid", "partial"], SOLAR_MAGNITUDE, solarDuration),
  lunarEclipses: eclipses("lunar", ["total", "partial", "penumbral"], "Umbral magnitude", lunarDuration),
  meteorShowers,
  solarFlares,
  cmes,
};

/** Both kinds of eclipses in one list: a subscription can cover both. */
export const anyEclipse: EventView<EclipseEvent> = {
  ...eventLists.solarEclipses,
  title: "Eclipses",
  columns: eventLists.solarEclipses.columns.map((column) =>
    column.label === SOLAR_MAGNITUDE ? { ...column, label: "Magnitude (umbral for lunar eclipses)" } : column,
  ),
  details: (event) =>
    (event.eclipse_type === "lunar" ? eventLists.lunarEclipses : eventLists.solarEclipses).details(event),
  notes: eventLists.solarEclipses.notes.slice(0, 1),
};

/** For the menu and the home page. */
export const eventPages = Object.values(eventLists).map(({ path, title, intro }) => ({ path, title, intro }));
