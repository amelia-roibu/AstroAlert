import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";
import { useAuth } from "./auth";

export type ApiData<T> =
  | { status: "loading"; previous: T | null }
  | { status: "ready"; data: T }
  // httpStatus: null cand nu a venit niciun raspuns
  // previous: datele raman pe ecran cand a esuat doar o actualizare facuta de pagina
  | { status: "failed"; message: string; httpStatus: number | null; previous: T | null };

/** Loads data of the logged in user again whenever the key changes. The key must describe the whole request. */
export function useApiData<T>(key: string, load: (token: string, signal: AbortSignal) => Promise<T>) {
  const { withToken } = useAuth();
  const [result, setResult] = useState<ApiData<T>>({ status: "loading", previous: null });
  const [attempt, setAttempt] = useState(0);
  // cheia pentru care urmatoarea cerere nu arata incarcarea
  const quietKey = useRef<string | null>(null);

  useEffect(() => {
    // raspunsul unei cereri mai vechi este ignorat
    const controller = new AbortController();
    const isQuiet = quietKey.current === key;
    quietKey.current = null;
    setResult((current) => {
      if (current.status === "loading" || (isQuiet && current.status === "ready")) return current;
      return { status: "loading", previous: current.status === "ready" ? current.data : current.previous };
    });
    withToken((token) => load(token, controller.signal)).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ status: "ready", data });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const message = error instanceof Error ? error.message : "Unexpected error.";
        const httpStatus = error instanceof ApiError ? error.status : null;
        setResult((current) => ({
          status: "failed",
          message,
          httpStatus,
          // doar dupa refresh starea este inca "ready"
          previous: current.status === "ready" ? current.data : null,
        }));
      },
    );
    return () => controller.abort();
    // load se schimba la fiecare randare, dar cererea lui este descrisa de key
  }, [withToken, key, attempt]);

  const reload = useCallback(() => setAttempt((current) => current + 1), []);
  /** Like reload, but the current data stays as it is until the answer comes. */
  const refresh = useCallback(() => {
    quietKey.current = key;
    setAttempt((current) => current + 1);
  }, [key]);
  const shown = result.status === "ready" ? result.data : result.previous;
  return { result, shown, reload, refresh };
}
