import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { ApiError, type SubscriptionType } from "./api";
import { Field } from "./Field";
import { formFields, type FormValues } from "./subscriptions";
import type { Lock } from "./useLock";

interface SubscriptionFormProps {
  type: SubscriptionType;
  /** The saved values, or the initial ones of a new subscription. */
  saved: FormValues;
  submitLabel: string;
  lock: Lock;
  /** Resolves when the API has saved the values, with the saved ones if the form stays open. */
  onSubmit: (values: FormValues) => Promise<FormValues | void>;
}

/** Removes a choice that no longer exists (for example "annular" for lunar eclipses), so it does not stay hidden. */
function withValidChoices(type: SubscriptionType, values: FormValues): FormValues {
  const next = { ...values };
  for (const { name, options } of formFields(type, next)) {
    if (options && next[name] && !options.includes(next[name])) next[name] = "";
  }
  return next;
}

/** The new values in the fields that still have the old ones; what was typed in the meantime is kept. */
function replaceUntouched(current: FormValues, old: FormValues, next: FormValues): FormValues {
  return Object.fromEntries(
    Object.entries(current).map(([name, value]) => [name, value === old[name] ? (next[name] ?? "") : value]),
  );
}

export function SubscriptionForm({ type, saved, submitLabel, lock, onSubmit }: SubscriptionFormProps) {
  const [values, setValues] = useState(saved);
  // valorile salvate se pot schimba si altfel (alt tab, apoi Deactivate): campurile neatinse le urmeaza,
  // altfel urmatoarea salvare le-ar trimite inapoi pe cele vechi
  const [base, setBase] = useState(saved);
  if (JSON.stringify(base) !== JSON.stringify(saved)) {
    setBase(saved);
    setValues((current) => withValidChoices(type, replaceUntouched(current, base, saved)));
  }
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [problems, setProblems] = useState<ReadonlyMap<string, string>>(new Map());
  const form = useRef<HTMLFormElement>(null);

  const fields = formFields(type, values);
  const known = new Set(fields.map(({ name }) => name));

  useEffect(() => {
    if (error !== null) form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [error]);

  function edit(name: string, value: string) {
    setValues((current) => withValidChoices(type, { ...current, [name]: value }));
    setProblems((current) => {
      const next = new Map(current);
      next.delete(name);
      return next;
    });
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void lock.run(async () => {
      setError(null);
      setProblems(new Map());
      try {
        // API-ul poate schimba forma unei valori: "m1.5" devine "M1.5"
        const answer = await onSubmit(values);
        if (answer) {
          // si base: altfel o valoare veche, scrisa din nou in timpul salvarii, ar parea neatinsa
          setBase(answer);
          setValues((current) => replaceUntouched(current, values, answer));
        }
      } catch (reason) {
        setError(reason instanceof Error ? reason : new Error("Unexpected error."));
        if (reason instanceof ApiError) setProblems(reason.fields);
      }
    });
  }

  const isAnswered = !(error instanceof ApiError) || error.status !== null;
  const hasOnlyFieldProblems =
    error instanceof ApiError && error.fields.size > 0 && [...error.fields.keys()].every((name) => known.has(name));

  return (
    <form ref={form} className="filters" onSubmit={submit}>
      {error && (
        <div role="alert" className="wide">
          <p>{hasOnlyFieldProblems ? "Not saved. Correct the marked fields." : error.message}</p>
          {!isAnswered && (
            <p>
              The subscription may have been saved. <Link to="/subscriptions">Check the list</Link> before you try
              again.
            </p>
          )}
        </div>
      )}
      {fields.map((field) => (
        <Field
          key={field.name}
          filter={field}
          value={values[field.name] ?? ""}
          onChange={(value) => edit(field.name, value)}
          error={problems.get(field.name)}
        />
      ))}
      <div className="buttons">
        {/* aria-disabled: cu disabled, focusul tastaturii s-ar pierde */}
        <button type="submit" aria-disabled={lock.isBusy}>
          {lock.isBusy ? "Please wait…" : submitLabel}
        </button>
      </div>
    </form>
  );
}
