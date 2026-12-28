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

function errorMessage(status: number, body: unknown): string {
  // mesajele API-ului sunt in "detail"; la validare (422) acesta poate fi o lista
  const detail = typeof body === "object" && body !== null && "detail" in body ? body.detail : null;
  if (typeof detail === "string") return detail;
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
