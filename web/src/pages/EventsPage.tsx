import { Fragment, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { getEvents, type EventListResponse } from "../api";
import type { EventList, Filter } from "../events";
import { formatDay } from "../time";

// evenimentul ales sta in adresa, alaturi de filtre
const EVENT_PARAM = "event";

type Result<E> =
  | { status: "loading"; previous: EventListResponse<E> | null }
  | { status: "ready"; list: EventListResponse<E> }
  | { status: "failed"; message: string };

/** The known filters from the page address, with the values that the API requires. */
function readFilters(filters: Filter[], address: URLSearchParams): URLSearchParams {
  const query = new URLSearchParams();
  for (const { name, type, options, defaultValue } of filters) {
    const value = address.get(name) || defaultValue?.();
    // o valoare pe care caseta sau lista de optiuni nu o poate arata nu este trimisa: ar fi un filtru ascuns
    if (!value || (type === "checkbox" && value !== "true") || (options && !options.includes(value))) continue;
    query.set(name, value);
  }
  return query;
}

interface Draft {
  /** The filters that the list shows, as text. */
  appliedTo: string;
  /** The values in the form, also those that are not applied yet. */
  values: URLSearchParams;
}

/** Follows a new page address, but keeps what was typed in the fields that the address did not change. */
function followAddress(filters: Filter[], draft: Draft, query: URLSearchParams): Draft {
  const applied = new URLSearchParams(draft.appliedTo);
  const values = new URLSearchParams(query);
  for (const { name } of filters) {
    const before = applied.get(name) ?? "";
    const typed = draft.values.get(name) ?? "";
    if (typed !== before && (query.get(name) ?? "") === before) values.set(name, typed);
  }
  return { appliedTo: query.toString(), values };
}

interface FieldProps {
  filter: Filter;
  value: string;
  onChange: (value: string) => void;
}

function FilterField({ filter, value, onChange }: FieldProps) {
  const { name, label, type, min, max, options, placeholder, defaultValue } = filter;
  if (type === "checkbox") {
    return (
      <label className="checkbox">
        <input
          type="checkbox"
          name={name}
          value="true"
          checked={value === "true"}
          onChange={(event) => onChange(event.target.checked ? "true" : "")}
        />
        {label}
      </label>
    );
  }
  return (
    <label>
      {label}
      {type === "select" ? (
        <select name={name} value={value} onChange={(event) => onChange(event.target.value)}>
          <option value="">any</option>
          {options?.map((option) => (
            <option key={option}>{option}</option>
          ))}
        </select>
      ) : (
        <input
          name={name}
          type={type === "integer" ? "number" : type}
          step={type === "integer" ? 1 : type === "number" ? "any" : undefined}
          min={min}
          max={max}
          placeholder={placeholder}
          required={defaultValue !== undefined}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </label>
  );
}

function period({ year, start_date, end_date }: EventListResponse<unknown>): string {
  if (start_date && end_date) return `${formatDay(start_date)} to ${formatDay(end_date)}`;
  return year === undefined ? "" : String(year);
}

export function EventsPage<E>({ list }: { list: EventList<E> }) {
  const [address, setAddress] = useSearchParams();
  const [result, setResult] = useState<Result<E>>({ status: "loading", previous: null });
  // creste cand aceleasi filtre sunt cerute din nou; filtrele noi schimba adresa, care porneste singura cererea
  const [attempt, setAttempt] = useState(0);
  const detailsId = useId();
  const selectedRow = useRef<HTMLTableRowElement>(null);
  const openedFromLink = useRef(address.has(EVENT_PARAM));

  const query = readFilters(list.filters, address);
  const queryText = query.toString();
  const selected = address.get(EVENT_PARAM);

  const [draft, setDraft] = useState<Draft>({ appliedTo: queryText, values: query });
  if (draft.appliedTo !== queryText) setDraft(followAddress(list.filters, draft, query));
  // campurile sunt recreate la Reset: o data scrisa pe jumatate nu are valoare, deci React nu ar sterge-o
  const [resets, setResets] = useState(0);

  useEffect(() => {
    document.title = `${list.title} · AstroAlert`;
    return () => {
      document.title = "AstroAlert";
    };
  }, [list]);

  useEffect(() => {
    // raspunsul unor filtre mai vechi este ignorat
    const controller = new AbortController();
    setResult((current) => {
      if (current.status === "loading") return current;
      return { status: "loading", previous: current.status === "ready" ? current.list : null };
    });
    getEvents<E>(list.apiPath, new URLSearchParams(queryText), controller.signal).then(
      (answer) => {
        if (!controller.signal.aborted) setResult({ status: "ready", list: answer });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setResult({ status: "failed", message: error instanceof Error ? error.message : "Unexpected error." });
      },
    );
    return () => controller.abort();
  }, [list, queryText, attempt]);

  useEffect(() => {
    // un link catre un eveniment poate deschide o lista lunga
    if (result.status !== "ready" || !openedFromLink.current) return;
    openedFromLink.current = false;
    selectedRow.current?.scrollIntoView({ block: "center" });
  }, [result]);

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new URLSearchParams();
    // din formular, nu din draft: o valoare gresita din adresa nu apare in camp, deci nu este trimisa
    for (const [name, value] of new FormData(event.currentTarget)) {
      if (typeof value === "string" && value.trim() !== "") values.set(name, value.trim());
    }
    show(values);
  }

  function reset() {
    const values = readFilters(list.filters, new URLSearchParams());
    setDraft({ appliedTo: values.toString(), values });
    setResets((current) => current + 1);
    show(new URLSearchParams());
  }

  function show(values: URLSearchParams) {
    const isSame = readFilters(list.filters, values).toString() === queryText;
    // aceleasi filtre: o cerere noua, dar fara inca o intrare in istoricul browserului
    setAddress(values, { replace: isSame });
    if (isSame) setAttempt((current) => current + 1);
  }

  function edit(name: string, value: string) {
    setDraft((current) => {
      const values = new URLSearchParams(current.values);
      values.set(name, value);
      return { ...current, values };
    });
  }

  function toggle(id: string) {
    // in timpul incarcarii lista este inca cea veche, iar perioada ei ar inlocui-o pe cea noua
    if (result.status !== "ready") return;
    const answer = result.list;
    const values = new URLSearchParams(queryText);
    if (id !== selected) {
      // perioada implicita se schimba de la o zi la alta, deci linkul o contine pe cea afisata
      if (answer.start_date) values.set("start_date", answer.start_date);
      if (answer.end_date) values.set("end_date", answer.end_date);
      values.set(EVENT_PARAM, id);
    }
    setAddress(values);
  }

  const shown = result.status === "ready" ? result.list : result.status === "loading" ? result.previous : null;
  const isSelectedShown = shown?.events.some((event) => list.eventId(event) === selected) ?? false;

  return (
    <>
      <h1>{list.title}</h1>
      <p>{list.intro}</p>

      <form className="filters" onSubmit={apply}>
        <Fragment key={resets}>
          {list.filters.map((filter) => (
            <FilterField
              key={filter.name}
              filter={filter}
              value={draft.values.get(filter.name) ?? ""}
              onChange={(value) => edit(filter.name, value)}
            />
          ))}
        </Fragment>
        <div className="buttons">
          <button type="submit">Apply</button>
          <button type="button" onClick={reset}>
            Reset
          </button>
        </div>
      </form>

      {result.status === "failed" && (
        <div role="alert">
          <p>{result.message}</p>
          <button type="button" onClick={() => setAttempt((current) => current + 1)}>
            Retry
          </button>
        </div>
      )}
      <p role="status">
        {result.status === "loading" && "Loading…"}
        {result.status === "ready" &&
          `${period(result.list)}: ${result.list.matched_events} of ${result.list.total_events} events match.`}
      </p>
      {result.status === "ready" && selected !== null && !isSelectedShown && (
        <p>The event from the link is not in this list. The filters may exclude it, or it was changed by an import.</p>
      )}

      {shown !== null && shown.events.length > 0 && (
        <div className="table" role="region" aria-label={list.title} tabIndex={0} aria-busy={result.status === "loading"}>
          <table>
            <thead>
              <tr>
                <th scope="col">Event</th>
                {list.columns.map(({ label }) => (
                  <th key={label} scope="col">
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.events.map((event) => {
                const id = list.eventId(event);
                const isOpen = id === selected;
                return (
                  <Fragment key={id}>
                    <tr ref={isOpen ? selectedRow : undefined}>
                      <th scope="row">
                        <button
                          type="button"
                          className="link"
                          aria-expanded={isOpen}
                          aria-controls={isOpen ? detailsId : undefined}
                          aria-disabled={result.status === "loading"}
                          onClick={() => toggle(id)}
                        >
                          {list.name(event)}
                        </button>
                      </th>
                      {list.columns.map(({ label, value }) => (
                        <td key={label}>{value(event)}</td>
                      ))}
                    </tr>
                    {isOpen && (
                      <tr id={detailsId}>
                        <td colSpan={list.columns.length + 1}>
                          <dl>
                            {list.details(event).map(([label, value]) => (
                              <div key={label}>
                                <dt>{label}</dt>
                                <dd>{value}</dd>
                              </div>
                            ))}
                          </dl>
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

      <ul className="notes">
        {list.notes.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
    </>
  );
}
