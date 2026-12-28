import { Fragment, useId, type Ref } from "react";
import type { EventView } from "./events";

interface EventsTableProps<E> {
  view: EventView<E>;
  events: E[];
  /** Id of the event with the details open. */
  selected: string | null;
  selectedRow?: Ref<HTMLTableRowElement>;
  isLoading: boolean;
  onToggle: (id: string) => void;
}

export function EventsTable<E>({ view, events, selected, selectedRow, isLoading, onToggle }: EventsTableProps<E>) {
  const detailsId = useId();
  if (events.length === 0) return null;
  return (
    <div className="table" role="region" aria-label={view.title} tabIndex={0} aria-busy={isLoading}>
      <table>
        <thead>
          <tr>
            <th scope="col">Event</th>
            {view.columns.map(({ label }) => (
              <th key={label} scope="col">
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {events.map((event) => {
            const id = view.eventId(event);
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
                      aria-disabled={isLoading}
                      onClick={() => onToggle(id)}
                    >
                      {view.name(event)}
                    </button>
                  </th>
                  {view.columns.map(({ label, value }) => (
                    <td key={label}>{value(event)}</td>
                  ))}
                </tr>
                {isOpen && (
                  <tr id={detailsId}>
                    <td colSpan={view.columns.length + 1}>
                      <dl>
                        {view.details(event).map(([label, value]) => (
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
  );
}

export function Notes({ notes }: { notes: string[] }) {
  return (
    <ul className="notes">
      {notes.map((note) => (
        <li key={note}>{note}</li>
      ))}
    </ul>
  );
}
