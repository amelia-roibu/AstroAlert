import type { ApiData } from "./useApiData";

/** The loading message, or the error with a Retry button. */
export function LoadStatus({ result, onRetry }: { result: ApiData<unknown>; onRetry: () => void }) {
  if (result.status === "loading") return <p role="status">Loading…</p>;
  if (result.status === "ready") return null;
  return (
    <div role="alert">
      <p>{result.message}</p>
      <button type="button" onClick={onRetry}>
        Retry
      </button>
    </div>
  );
}
