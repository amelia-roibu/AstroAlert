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

/** status is null when no answer could be read: the API is stopped or the browser blocked the answer. */
export class ApiError extends Error {
  readonly status: number | null;

  constructor(status: number | null, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  token?: string;
  body?: unknown;
  signal?: AbortSignal;
}

/** One entry of FastAPI's validation errors: {"loc": ["query", "year"], "msg": "..."}. */
function validationProblem(item: unknown): string | null {
  if (typeof item !== "object" || item === null || !("loc" in item) || !("msg" in item)) return null;
  const field = Array.isArray(item.loc) ? item.loc.at(-1) : null;
  return `${String(field).replaceAll("_", " ")}: ${String(item.msg)}.`;
}

function errorMessage(status: number, body: unknown): string {
  // mesajele API-ului sunt in "detail"; la validare (422) acesta poate fi o lista
  const detail = typeof body === "object" && body !== null && "detail" in body ? body.detail : null;
  if (typeof detail === "string") return detail;
  if (status === 422 && Array.isArray(detail)) {
    const problems = detail.map(validationProblem).filter((problem) => problem !== null);
    if (problems.length > 0) return problems.join(" ");
  }
  if (status === 422) return "The API did not accept the values that were sent.";
  return `The API answered with an error (${status}).`;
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
  if (!response.ok) throw new ApiError(response.status, errorMessage(response.status, data));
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
