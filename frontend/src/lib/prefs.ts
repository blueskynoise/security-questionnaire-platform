import { useCallback, useState, useSyncExternalStore } from "react";

/** A layout preference kept in this browser (panels open, last tab). Never holds workspace data. */
export function usePref<T extends string | boolean>(key: string, initial: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(`sqp-${key}`);
      if (raw === null) return initial;
      return (typeof initial === "boolean" ? raw === "1" : raw) as T;
    } catch {
      return initial;
    }
  });
  const set = useCallback(
    (v: T) => {
      setValue(v);
      try {
        localStorage.setItem(`sqp-${key}`, typeof v === "boolean" ? (v ? "1" : "0") : v);
      } catch {
        // Private windows may refuse storage; the choice still holds until the page closes.
      }
    },
    [key],
  );
  return [value, set];
}

export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    useCallback(
      (notify) => {
        const m = window.matchMedia(query);
        m.addEventListener("change", notify);
        return () => m.removeEventListener("change", notify);
      },
      [query],
    ),
    () => window.matchMedia(query).matches,
  );
}
