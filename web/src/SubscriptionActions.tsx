import { useEffect, useRef, useState } from "react";
import { ApiError, deleteSubscription, updateSubscription, type Subscription } from "./api";
import { useAuth } from "./auth";
import type { Lock } from "./useLock";

interface SubscriptionActionsProps {
  subscription: Subscription;
  lock: Lock;
  /** The message of an earlier action is no longer true or useful. */
  onStart: () => void;
  onChanged: (subscription: Subscription) => void;
  onDeleted: () => void;
}

/** Activate or deactivate, and delete after a confirmation. */
export function SubscriptionActions({ subscription, lock, onStart, onChanged, onDeleted }: SubscriptionActionsProps) {
  const { withToken } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [isConfirming, setIsConfirming] = useState(false);
  const deleteButton = useRef<HTMLButtonElement>(null);
  const confirmation = useRef<HTMLDivElement>(null);
  const { id, is_active: isActive } = subscription;

  useEffect(() => {
    if (isConfirming) confirmation.current?.focus();
  }, [isConfirming]);

  function send(action: () => Promise<void>) {
    void lock.run(async () => {
      setError(null);
      onStart();
      try {
        await action();
      } catch (reason) {
        const message = reason instanceof Error ? reason.message : "Unexpected error.";
        const isAnswered = !(reason instanceof ApiError) || reason.status !== null;
        setError(isAnswered ? message : `${message} The change may have been saved: reload the page to check.`);
      }
    });
  }

  const toggle = () =>
    send(async () => onChanged(await withToken((token) => updateSubscription(token, id, { is_active: !isActive }))));

  const remove = () =>
    send(async () => {
      try {
        await withToken((token) => deleteSubscription(token, id));
      } catch (reason) {
        // 404: a fost sters deja, de exemplu din alt tab
        if (!(reason instanceof ApiError && reason.status === 404)) throw reason;
      }
      onDeleted();
    });

  function cancel() {
    setIsConfirming(false);
    deleteButton.current?.focus();
  }

  return (
    <div className="actions">
      <div className="buttons">
        <button type="button" aria-disabled={lock.isBusy} onClick={toggle}>
          {isActive ? "Deactivate" : "Activate"}
        </button>
        <button
          ref={deleteButton}
          type="button"
          aria-expanded={isConfirming}
          onClick={() => setIsConfirming((current) => !current)}
        >
          Delete…
        </button>
      </div>
      {isConfirming && (
        <div ref={confirmation} role="group" aria-label="Confirm the deletion" tabIndex={-1}>
          <p>
            Delete this subscription and its notification history permanently?
            {isActive && " To only stop the emails, deactivate it instead."}
          </p>
          <div className="buttons">
            <button type="button" aria-disabled={lock.isBusy} onClick={remove}>
              Delete permanently
            </button>
            <button type="button" onClick={cancel}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
