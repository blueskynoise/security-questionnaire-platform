import { useEffect, useRef, useState } from "react";

/** A search box whose words live in the address. Words still being typed are never overwritten by the
 *  address catching up; going back, or following a link, does replace them. */
export function useTyped(value: string, commit: (v: string) => void, delay = 200): [string, (v: string) => void] {
  const [text, setText] = useState(value);
  const sent = useRef(value);
  const save = useRef(commit);
  save.current = commit;
  useEffect(() => {
    if (value === sent.current) return;
    sent.current = value;
    setText(value);
  }, [value]);
  useEffect(() => {
    if (text.trim() === sent.current.trim()) return;
    const wait = setTimeout(() => {
      sent.current = text;
      save.current(text);
    }, delay);
    return () => clearTimeout(wait);
  }, [text, delay]);
  return [text, setText];
}
