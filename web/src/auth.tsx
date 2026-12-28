import { createContext, use, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, devLogin, getMe, type Me } from "./api";

// sessionStorage: token-ul rezista la reincarcarea paginii si dispare la inchiderea tabului
const TOKEN_KEY = "astroalert.token";

type Session =
  | { status: "anonymous"; notice?: string }
  | { status: "loading"; token: string }
  | { status: "ready"; token: string; me: Me }
  // token-ul este pastrat: API-ul poate fi doar oprit
  | { status: "failed"; token: string; message: string };

interface Auth {
  session: Session;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  retry: () => void;
  /** Runs a request with the token of the session. If the API refuses the token, the session ends. */
  withToken: <T>(send: (token: string) => Promise<T>) => Promise<T>;
}

const EXPIRED: Session = { status: "anonymous", notice: "Your session is no longer valid. Log in again." };

const AuthContext = createContext<Auth | null>(null);

function storedSession(): Session {
  const token = sessionStorage.getItem(TOKEN_KEY);
  return token === null ? { status: "anonymous" } : { status: "loading", token };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session>(storedSession);
  // creste la fiecare login si logout: raspunsul unui login mai vechi nu mai schimba sesiunea
  const attempt = useRef(0);
  const loadingToken = session.status === "loading" ? session.token : null;

  useEffect(() => {
    if (loadingToken === null) return;
    // un raspuns sosit dupa logout sau dupa alt login este ignorat
    const controller = new AbortController();
    getMe(loadingToken, controller.signal).then(
      (me) => {
        if (!controller.signal.aborted) setSession({ status: "ready", token: loadingToken, me });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (error instanceof ApiError && error.status === 401) {
          sessionStorage.removeItem(TOKEN_KEY);
          setSession(EXPIRED);
        } else {
          const message = error instanceof Error ? error.message : "Unexpected error.";
          setSession({ status: "failed", token: loadingToken, message });
        }
      },
    );
    return () => controller.abort();
  }, [loadingToken]);

  const login = useCallback(async (username: string, password: string) => {
    const current = ++attempt.current;
    const { access_token: token } = await devLogin(username, password);
    if (current !== attempt.current) return;
    sessionStorage.setItem(TOKEN_KEY, token);
    setSession({ status: "loading", token });
  }, []);

  const logout = useCallback(() => {
    attempt.current++;
    sessionStorage.removeItem(TOKEN_KEY);
    setSession({ status: "anonymous" });
  }, []);

  const retry = useCallback(() => {
    setSession((current) => (current.status === "failed" ? { status: "loading", token: current.token } : current));
  }, []);

  const readyToken = session.status === "ready" ? session.token : null;
  const withToken = useCallback(
    async <T,>(send: (token: string) => Promise<T>): Promise<T> => {
      if (readyToken === null) throw new Error("You are not logged in.");
      try {
        return await send(readyToken);
      } catch (error) {
        // un raspuns intarziat al unei sesiuni mai vechi nu o inchide pe cea noua
        const isCurrent = sessionStorage.getItem(TOKEN_KEY) === readyToken;
        if (error instanceof ApiError && error.status === 401 && isCurrent) {
          sessionStorage.removeItem(TOKEN_KEY);
          setSession(EXPIRED);
        }
        throw error;
      }
    },
    [readyToken],
  );

  const auth = useMemo(
    () => ({ session, login, logout, retry, withToken }),
    [session, login, logout, retry, withToken],
  );
  return <AuthContext value={auth}>{children}</AuthContext>;
}

export function useAuth(): Auth {
  const auth = use(AuthContext);
  if (auth === null) throw new Error("useAuth must be used inside AuthProvider");
  return auth;
}
