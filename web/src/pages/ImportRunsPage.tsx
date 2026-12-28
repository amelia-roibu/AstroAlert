import { Fragment, useEffect, useId, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  ApiError,
  getImportRun,
  getImportRuns,
  IMPORT_SOURCES,
  requestImport,
  RUN_STATUSES,
  type ImportRun,
} from "../api";
import { useAuth } from "../auth";
import { Moment } from "../events";
import { Notes } from "../EventsTable";
import { LoadStatus } from "../LoadStatus";
import { PAGE_SIZE, Pager, usePage } from "../Pager";
import { useApiData } from "../useApiData";
import { useLock } from "../useLock";
import { useTitle } from "../useTitle";

const REFRESH_MS = 5000;

const NOTES = [
  'A "requested" run waits until the worker (python -m app.worker) is running. Then it is started within a minute, ' +
    "after the imports that are already in progress.",
  'A worker that is stopped suddenly leaves its run "running". That run is not continued; request a new one.',
  '"Updated" counts the existing events whose values really changed.',
];

const isActive = ({ status }: ImportRun) => status === "requested" || status === "running";

function RequestImport({ onDone }: { onDone: () => void }) {
  const { withToken } = useAuth();
  const lock = useLock();
  const [message, setMessage] = useState("");
  const [error, setError] = useState<string | null>(null);

  function send(source: string) {
    void lock.run(async () => {
      setMessage("");
      setError(null);
      try {
        const run = await withToken((token) => requestImport(token, source));
        // API-ul nu spune daca rularea este noua sau una care astepta deja
        setMessage(`Run #${run.id} for ${source} is ${run.status}.`);
        onDone();
      } catch (reason) {
        const text = reason instanceof Error ? reason.message : "Unexpected error.";
        const isAnswered = !(reason instanceof ApiError) || reason.status !== null;
        setError(isAnswered ? text : `${text} The request may have been recorded: check the list.`);
      }
    });
  }

  return (
    <section aria-labelledby="request">
      <h2 id="request">Request an import</h2>
      <p>If a run of the same source is already waiting, that one is used.</p>
      <div className="buttons">
        {IMPORT_SOURCES.map((source) => (
          <button key={source} type="button" aria-disabled={lock.isBusy} onClick={() => send(source)}>
            {source}
          </button>
        ))}
      </div>
      <p role="status">{message}</p>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

function RunDetails({ run }: { run: ImportRun }) {
  // cu starea in key: detaliile sunt cerute din nou cand rularea avanseaza
  const { result, shown, reload } = useApiData(`${run.id} ${run.status}`, (token, signal) =>
    getImportRun(token, run.id, signal),
  );
  return (
    <>
      <LoadStatus result={result} onRetry={reload} />
      {shown !== null && (
        <dl>
          <div>
            <dt>Requested</dt>
            <dd>
              <Moment value={shown.requested_at} />
            </dd>
          </div>
          <div>
            <dt>Started</dt>
            <dd>{shown.started_at === null ? "Not yet" : <Moment value={shown.started_at} />}</dd>
          </div>
          <div>
            <dt>Finished</dt>
            <dd>{shown.finished_at === null ? "Not yet" : <Moment value={shown.finished_at} />}</dd>
          </div>
          {shown.status === "failed" && (
            <>
              <div>
                <dt>Error</dt>
                <dd>{shown.error_type ?? "Unknown"}</dd>
              </div>
              <div className="wide">
                <dt>Message</dt>
                <dd className="message">{shown.error_message ?? "Unknown"}</dd>
              </div>
            </>
          )}
        </dl>
      )}
    </>
  );
}

function FilterSelect({ name, label, options }: { name: string; label: string; options: readonly string[] }) {
  const [address, setAddress] = useSearchParams();
  const value = address.get(name) ?? "";
  return (
    <label>
      {label}
      <select
        // o valoare necunoscuta din adresa nu este trimisa API-ului (vezi chosen)
        value={options.includes(value) ? value : ""}
        onChange={(event) => {
          const chosen = event.target.value;
          setAddress((current) => {
            const next = new URLSearchParams(current);
            // alt filtru inseamna alta lista, deci prima ei pagina
            next.delete("page");
            if (chosen === "") next.delete(name);
            else next.set(name, chosen);
            return next;
          });
        }}
      >
        <option value="">any</option>
        {options.map((option) => (
          <option key={option}>{option}</option>
        ))}
      </select>
    </label>
  );
}

function chosen(value: string | null, options: readonly string[]): string | null {
  return value !== null && options.includes(value) ? value : null;
}

export function ImportRunsPage() {
  useTitle("Import runs");
  const [address] = useSearchParams();
  const page = usePage();
  const source = chosen(address.get("source"), IMPORT_SOURCES);
  const status = chosen(address.get("status"), RUN_STATUSES);
  const { result, shown, reload, refresh } = useApiData(`${source} ${status} ${page}`, (token, signal) =>
    getImportRuns(token, { source, status }, PAGE_SIZE, (page - 1) * PAGE_SIZE, signal),
  );
  const [opened, setOpened] = useState<number | null>(null);
  const detailsId = useId();

  useEffect(() => {
    // fiecare raspuns este un result nou, deci porneste urmatoarea asteptare
    if (result.status !== "ready" || !result.data.runs.some(isActive)) return;
    let isDue = false;
    const refreshIfVisible = () => {
      if (isDue && document.visibilityState === "visible") refresh();
    };
    const timer = setTimeout(() => {
      isDue = true;
      refreshIfVisible();
    }, REFRESH_MS);
    document.addEventListener("visibilitychange", refreshIfVisible);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", refreshIfVisible);
    };
  }, [result, refresh]);

  return (
    <>
      <h1>Import runs</h1>
      <RequestImport onDone={reload} />

      <h2>Runs</h2>
      <div className="filters">
        <FilterSelect name="source" label="Source" options={IMPORT_SOURCES} />
        <FilterSelect name="status" label="Status" options={RUN_STATUSES} />
        <div className="buttons">
          <button type="button" onClick={reload}>
            Refresh
          </button>
        </div>
      </div>
      <LoadStatus result={result} onRetry={reload} />
      {shown !== null && <p>{shown.total_runs === 0 ? "No runs match." : `${shown.total_runs} runs, newest first.`}</p>}
      {shown !== null && shown.runs.length > 0 && (
        <div
          className="table"
          role="region"
          aria-label="Import runs"
          tabIndex={0}
          aria-busy={result.status === "loading"}
        >
          <table>
            <thead>
              <tr>
                <th scope="col">Run</th>
                <th scope="col">Source</th>
                <th scope="col">Status</th>
                <th scope="col">Requested</th>
                <th scope="col">Fetched</th>
                <th scope="col">Added</th>
                <th scope="col">Updated</th>
              </tr>
            </thead>
            <tbody>
              {shown.runs.map((run) => {
                const isOpen = run.id === opened;
                return (
                  <Fragment key={run.id}>
                    <tr>
                      <th scope="row">
                        <button
                          type="button"
                          className="link"
                          aria-expanded={isOpen}
                          aria-controls={isOpen ? detailsId : undefined}
                          onClick={() => setOpened(isOpen ? null : run.id)}
                        >
                          #{run.id}
                        </button>
                      </th>
                      <td>{run.source}</td>
                      <td>{run.status}</td>
                      <td>
                        <Moment value={run.requested_at} />
                      </td>
                      <td>{run.records_fetched ?? "–"}</td>
                      <td>{run.records_inserted ?? "–"}</td>
                      <td>{run.records_updated ?? "–"}</td>
                    </tr>
                    {isOpen && (
                      <tr id={detailsId}>
                        <td colSpan={7}>
                          <RunDetails run={run} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {shown !== null && <Pager page={page} total={shown.total_runs} isLoading={result.status === "loading"} />}
      <Notes notes={NOTES} />
    </>
  );
}
