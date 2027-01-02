import { useCallback, useEffect, useRef } from "react";
import { useSearchParams } from "react-router-dom";

/** What a page shows, kept in its address: searches, filters, the open item. Links lead to it and going back
 *  returns to it. Changes made before the address has caught up add to each other; the router's own updater
 *  starts again from the last rendered address, so the second of two would undo the first.
 *
 *  Once the page is gone its address is no longer its to change: an answer that arrives late must not pull
 *  someone back from where they went. A change then does nothing and returns false. */
export function useAddress(): [URLSearchParams, (patch: Record<string, string | null | undefined>) => boolean] {
  const [params, setParams] = useSearchParams();
  const shown = useRef(params);
  const next = useRef(params);
  if (shown.current !== params) {
    shown.current = params;
    next.current = params;
  }
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);
  const change = useCallback(
    (patch: Record<string, string | null | undefined>) => {
      if (!here.current) return false;
      const n = new URLSearchParams(next.current);
      for (const [k, v] of Object.entries(patch)) {
        if (v) n.set(k, v);
        else n.delete(k);
      }
      next.current = n;
      setParams(n, { replace: true });
      return true;
    },
    [setParams],
  );
  return [params, change];
}
