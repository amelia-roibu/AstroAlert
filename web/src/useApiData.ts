import { useCallback, useEffect, useState } from "react";
import { ApiError } from "./api";
import { useAuth } from "./auth";

export type ApiData<T> =
  | { status: "loading"; previous: T | null }
  | { status: "ready"; data: T }
  // httpStatus: null cand nu a venit niciun raspuns
  | { status: "failed"; message: string; httpStatus: number | null };

/** Loads data of the logged in user again whenever the key changes. The key must describe the whole request. */
export function useApiData<T>(key: string, load: (token: string, signal: AbortSignal) => Promise<T>) {
  const { withToken } = useAuth();
  const [result, setResult] = useState<ApiData<T>>({ status: "loading", previous: null });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    // raspunsul unei cereri mai vechi este ignorat
    const controller = new AbortController();
    setResult((current) => {
      if (current.status === "loading") return current;
      return { status: "loading", previous: current.status === "ready" ? current.data : null };
    });
    withToken((token) => load(token, controller.signal)).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ status: "ready", data });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        const message = error instanceof Error ? error.message : "Unexpected error.";
        setResult({ status: "failed", message, httpStatus: error instanceof ApiError ? error.status : null });
      },
    );
    return () => controller.abort();
    // load se schimba la fiecare randare, dar cererea lui este descrisa de key
  }, [withToken, key, attempt]);

  const reload = useCallback(() => setAttempt((current) => current + 1), []);
  const shown = result.status === "ready" ? result.data : result.status === "loading" ? result.previous : null;
  return { result, shown, reload };
}
