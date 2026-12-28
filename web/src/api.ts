// clientul API-ului: singurul loc care apeleaza fetch

const API_URL = (import.meta.env.VITE_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface Me {
  email: string | null;
  roles: string[];
}

interface AstronomicalEvent {
  id: string;
  name: string;
  /** Calendar date without a time zone: YYYY-MM-DD. */
  event_date: string;
  source: string;
}

export interface NeoEvent extends AstronomicalEvent {
  /** Unique for each approach; id belongs to the asteroid, which can approach more than once. */
  external_id: string;
  close_approach_date: string;
  is_potentially_hazardous: boolean;
  estimated_diameter_km: number;
  miss_distance_km: number;
  relative_velocity_km_h: number;
  orbiting_body: string;
}

export interface EclipseEvent extends AstronomicalEvent {
  eclipse_type: "solar" | "lunar";
  eclipse_subtype: string;
  greatest_eclipse_td: string | null;
  magnitude: number | null;
  saros_number: number | null;
  duration: string | null;
  visibility_regions: string | null;
}

// momentele de mai jos sunt in UTC, dar API-ul le trimite fara "Z"
export interface MeteorShowerEvent extends AstronomicalEvent {
  shower_code: string;
  iau_number: number;
  peak_at: string;
  peak_solar_longitude_deg: number;
  activity_start: string;
  activity_end: string;
  zhr: number;
  radiant_ra_deg: number;
  radiant_dec_deg: number;
  velocity_km_s: number;
  dataset_edition: string;
}

export interface SolarFlareEvent extends AstronomicalEvent {
  class_type: string;
  class_letter: string;
  class_magnitude: number;
  begin_time: string;
  peak_time: string;
  end_time: string | null;
  active_region: number | null;
}

export interface CmeEvent extends AstronomicalEvent {
  start_time: string;
  speed_km_s: number | null;
  half_angle_deg: number | null;
  cme_type: string | null;
  analysis_feature_code: string | null;
  analysis_submission_time: string | null;
  earth_impact: string;
  earth_arrival_time: string | null;
  earth_impact_model_completion_time: string | null;
  earth_impact_simulation_id: number | null;
  earth_impact_simulation_au: number | null;
  earth_impact_feature_code: string | null;
  earth_impact_predicted: boolean | null;
}

/** The lists have either a year or a range of dates. */
export interface EventListResponse<E> {
  year?: number;
  start_date?: string;
  end_date?: string;
  total_events: number;
  matched_events: number;
  events: E[];
}

export type SubscriptionType = "NEO" | "ECLIPSE" | "METEOR_SHOWER" | "SOLAR_FLARE" | "CME";

/** Criteria that are not set, or do not apply to the event type, are null. */
export interface Subscription {
  id: number;
  event_type: SubscriptionType;
  trigger: "on_appearance" | "reminder";
  remind_days_before: number | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  hazardous_only: boolean | null;
  max_distance_km: number | null;
  min_diameter_km: number | null;
  eclipse_type: "solar" | "lunar" | null;
  eclipse_subtype: string | null;
  visibility_region: string | null;
  min_magnitude: number | null;
  min_zhr: number | null;
  min_flare_class: string | null;
  min_cme_speed_km_s: number | null;
}

/** Values sent for the criteria and for the other fields of a subscription, by API name. */
export type SubscriptionFields = Record<string, string | number | boolean | null>;

export interface SubscriptionListResponse {
  total_subscriptions: number;
  subscriptions: Subscription[];
}

export interface MatchingEventsResponse<E> {
  total_events: number;
  events: E[];
}

export interface Notification {
  id: number;
  subscription_id: number;
  status: "pending" | "sent" | "failed";
  created_at: string;
  sent_at: string | null;
  event: { event_type: string; name: string; event_date: string };
}

export interface NotificationListResponse {
  total_notifications: number;
  notifications: Notification[];
}

/** Same names as in the API (app/core/sources.py). */
export const IMPORT_SOURCES = ["neo", "eclipses", "meteor-showers", "solar-flares", "cmes"];
export const RUN_STATUSES = ["requested", "running", "succeeded", "failed"];

export interface ImportRun {
  id: number;
  source: string;
  status: string;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  records_fetched: number | null;
  records_inserted: number | null;
  records_updated: number | null;
  error_type: string | null;
}

export interface ImportRunDetails extends ImportRun {
  error_message: string | null;
}

export interface ImportRunListResponse {
  total_runs: number;
  runs: ImportRun[];
}

/** status is null when no answer could be read: the API is stopped or the browser blocked the answer. */
export class ApiError extends Error {
  readonly status: number | null;
  /** Validation messages by field name; empty for the other errors. */
  readonly fields: ReadonlyMap<string, string>;

  constructor(status: number | null, message: string, fields: ReadonlyMap<string, string> = new Map()) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fields = fields;
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  token?: string;
  body?: unknown;
  signal?: AbortSignal;
}

/** FastAPI's validation errors, [{"loc": ["query", "year"], "msg": "..."}], as messages by field name. */
function validationProblems(detail: unknown[]): Map<string, string> {
  const problems = new Map<string, string>();
  for (const item of detail) {
    if (typeof item !== "object" || item === null || !("loc" in item) || !("msg" in item)) continue;
    const field = String(Array.isArray(item.loc) ? item.loc.at(-1) : null);
    if (!problems.has(field)) problems.set(field, `${String(item.msg)}.`);
  }
  return problems;
}

function apiError(status: number, body: unknown): ApiError {
  // mesajele API-ului sunt in "detail"; la validare (422) acesta poate fi o lista
  const detail = typeof body === "object" && body !== null && "detail" in body ? body.detail : null;
  if (typeof detail === "string") return new ApiError(status, detail);
  if (status === 422) {
    const fields = validationProblems(Array.isArray(detail) ? detail : []);
    const message = [...fields].map(([field, problem]) => `${field.replaceAll("_", " ")}: ${problem}`).join(" ");
    return new ApiError(status, message || "The API did not accept the values that were sent.", fields);
  }
  return new ApiError(status, `The API answered with an error (${status}).`);
}

async function request<T>(path: string, { method = "GET", token, body, signal }: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (token !== undefined) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  let text: string;
  try {
    response = await fetch(API_URL + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    text = await response.text();
  } catch (error) {
    if (signal?.aborted) throw error;
    // browserul nu spune care dintre cauze este cea reala
    throw new ApiError(
      null,
      `No answer from the API at ${API_URL}. Check that it is running and that its WEB_ORIGIN is ${location.origin}.`,
    );
  }

  let data: unknown;
  try {
    data = text === "" ? null : JSON.parse(text);
  } catch {
    if (response.ok) throw unexpectedAnswer();
  }
  if (!response.ok) throw apiError(response.status, data);
  return data as T;
}

// VITE_API_URL poate indica din greseala alt server, care raspunde 200 cu altceva
function unexpectedAnswer(): ApiError {
  return new ApiError(null, `The server at ${API_URL} did not answer like the AstroAlert API. Check VITE_API_URL.`);
}

/** Development identity provider only; replaced by Microsoft Entra in Azure. */
export async function devLogin(username: string, password: string): Promise<TokenResponse> {
  try {
    const answer = await request<TokenResponse | null>("/dev/identity/login", {
      method: "POST",
      body: { username, password },
    });
    if (typeof answer?.access_token !== "string") throw unexpectedAnswer();
    return answer;
  } catch (error) {
    // ruta nu exista decat cu APP_ENV=development
    if (error instanceof ApiError && error.status === 404) {
      throw new ApiError(404, "The development login is not enabled in the API (APP_ENV=development).");
    }
    throw error;
  }
}

export async function getMe(token: string, signal?: AbortSignal): Promise<Me> {
  const me = await request<Me | null>("/api/me", { token, signal });
  if (!Array.isArray(me?.roles)) throw unexpectedAnswer();
  return me;
}

/** Public lists: no token is sent. The filters have the names of the API parameters. */
export async function getEvents<E>(
  path: string,
  filters: URLSearchParams,
  signal?: AbortSignal,
): Promise<EventListResponse<E>> {
  const query = filters.toString();
  const answer = await request<EventListResponse<E> | null>(query ? `${path}?${query}` : path, { signal });
  if (!Array.isArray(answer?.events)) throw unexpectedAnswer();
  return answer;
}

const SUBSCRIPTIONS = "/api/subscriptions";

function page(limit: number, offset: number): string {
  return `?limit=${limit}&offset=${offset}`;
}

function checkSubscription(answer: Subscription | null): Subscription {
  if (typeof answer?.id !== "number") throw unexpectedAnswer();
  return answer;
}

export async function getSubscriptions(
  token: string,
  limit: number,
  offset: number,
  signal?: AbortSignal,
): Promise<SubscriptionListResponse> {
  const path = SUBSCRIPTIONS + page(limit, offset);
  const answer = await request<SubscriptionListResponse | null>(path, { token, signal });
  if (!Array.isArray(answer?.subscriptions)) throw unexpectedAnswer();
  return answer;
}

export async function getSubscription(token: string, id: string, signal?: AbortSignal): Promise<Subscription> {
  const path = `${SUBSCRIPTIONS}/${encodeURIComponent(id)}`;
  return checkSubscription(await request<Subscription | null>(path, { token, signal }));
}

export async function createSubscription(token: string, fields: SubscriptionFields): Promise<Subscription> {
  return checkSubscription(
    await request<Subscription | null>(SUBSCRIPTIONS, { method: "POST", token, body: fields }),
  );
}

/** Only the sent fields change; null clears a criterion. */
export async function updateSubscription(
  token: string,
  id: number,
  changes: SubscriptionFields,
): Promise<Subscription> {
  return checkSubscription(
    await request<Subscription | null>(`${SUBSCRIPTIONS}/${id}`, { method: "PATCH", token, body: changes }),
  );
}

export async function deleteSubscription(token: string, id: number): Promise<void> {
  await request<null>(`${SUBSCRIPTIONS}/${id}`, { method: "DELETE", token });
}

export async function getMatchingEvents<E>(
  token: string,
  id: number,
  limit: number,
  offset: number,
  signal?: AbortSignal,
): Promise<MatchingEventsResponse<E>> {
  const path = `${SUBSCRIPTIONS}/${id}/matching-events${page(limit, offset)}`;
  const answer = await request<MatchingEventsResponse<E> | null>(path, { token, signal });
  if (!Array.isArray(answer?.events)) throw unexpectedAnswer();
  return answer;
}

export async function getNotifications(
  token: string,
  limit: number,
  offset: number,
  signal?: AbortSignal,
): Promise<NotificationListResponse> {
  const path = `/api/me/notifications${page(limit, offset)}`;
  const answer = await request<NotificationListResponse | null>(path, { token, signal });
  if (!Array.isArray(answer?.notifications)) throw unexpectedAnswer();
  return answer;
}

const IMPORTS = "/api/admin/ingestion";

export async function getImportRuns(
  token: string,
  filters: { source: string | null; status: string | null },
  limit: number,
  offset: number,
  signal?: AbortSignal,
): Promise<ImportRunListResponse> {
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (filters.source !== null) query.set("source", filters.source);
  if (filters.status !== null) query.set("status", filters.status);
  const answer = await request<ImportRunListResponse | null>(`${IMPORTS}/runs?${query}`, { token, signal });
  if (!Array.isArray(answer?.runs)) throw unexpectedAnswer();
  return answer;
}

export async function getImportRun(token: string, id: number, signal?: AbortSignal): Promise<ImportRunDetails> {
  const answer = await request<ImportRunDetails | null>(`${IMPORTS}/runs/${id}`, { token, signal });
  if (typeof answer?.id !== "number") throw unexpectedAnswer();
  return answer;
}

/** Only records the request; the worker runs the import. */
export async function requestImport(token: string, source: string): Promise<ImportRun> {
  const answer = await request<ImportRun | null>(`${IMPORTS}/${source}/run`, { method: "POST", token });
  if (typeof answer?.id !== "number") throw unexpectedAnswer();
  return answer;
}

/** The token from the email link takes the place of the login. Repeating the request is harmless. */
export async function unsubscribe(emailToken: string): Promise<void> {
  const answer = await request<{ status?: unknown } | null>("/api/unsubscribe", {
    method: "POST",
    body: { token: emailToken },
  });
  if (answer?.status !== "unsubscribed") throw unexpectedAnswer();
}
