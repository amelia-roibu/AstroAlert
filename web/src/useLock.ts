import { useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";

export interface Lock {
  isBusy: boolean;
  /** Runs one action at a time; while it runs, the other ones are ignored. */
  run: (action: () => Promise<void>) => Promise<void>;
}

/** Shared by the actions that change the same data: answers in another order would show an old state. */
export function useLock(): Lock {
  const [isBusy, setIsBusy] = useState(false);
  // ref: al doilea clic poate veni inainte ca butonul sa fie randat din nou
  const isRunning = useRef(false);
  const run = useCallback(async (action: () => Promise<void>) => {
    if (isRunning.current) return;
    isRunning.current = true;
    setIsBusy(true);
    try {
      await action();
    } finally {
      isRunning.current = false;
      setIsBusy(false);
    }
  }, []);
  return useMemo(() => ({ isBusy, run }), [isBusy, run]);
}

/** False after the user leaves the page: a late answer must not navigate anymore. */
export function useIsOpen(): RefObject<boolean> {
  const isOpen = useRef(false);
  useEffect(() => {
    isOpen.current = true;
    return () => {
      isOpen.current = false;
    };
  }, []);
  return isOpen;
}
