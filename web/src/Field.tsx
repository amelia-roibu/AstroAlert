import { useId } from "react";
import type { Filter } from "./events";

interface FieldProps {
  filter: Filter;
  value: string;
  onChange: (value: string) => void;
  /** Shown under the field. */
  error?: string;
}

/** One field of a form, with the message of the API next to it. */
export function Field({ filter, value, onChange, error }: FieldProps) {
  const { name, label, type, min, max, options, placeholder, defaultValue } = filter;
  const errorId = useId();
  const described = { "aria-invalid": error !== undefined, "aria-describedby": error && errorId };
  const problem = error && (
    <p id={errorId} className="error">
      {error}
    </p>
  );

  if (type === "checkbox") {
    return (
      <div className="field">
        <label className="checkbox">
          <input
            type="checkbox"
            name={name}
            value="true"
            checked={value === "true"}
            onChange={(event) => onChange(event.target.checked ? "true" : "")}
            {...described}
          />
          {label}
        </label>
        {problem}
      </div>
    );
  }
  return (
    <div className="field">
      <label>
        {label}
        {type === "select" ? (
          <select name={name} value={value} onChange={(event) => onChange(event.target.value)} {...described}>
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
            {...described}
          />
        )}
      </label>
      {problem}
    </div>
  );
}
