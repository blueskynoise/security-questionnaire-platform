import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useState } from "react";
import { startDraft, undecided, type Draft, type TopicDetail } from "../../lib/review";

const key = (id: string) => ["review-draft", id] as const;
type Kept = { revision: number; draft: Draft };

/** The decision being made on one topic. Mount it per topic and revision, so it never shows another's.
 *
 *  A half-made decision survives going to look something up and coming back. It is kept with the other data
 *  of this session, in memory: signing out drops it, and nothing is written to the browser's storage. */
export function useDecision(t: TopicDetail): [Draft, (next: (d: Draft) => Draft) => void] {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Draft>(() => {
    const kept = qc.getQueryData<Kept>(key(t.id));
    return kept?.revision === t.revision && undecided(t).every((s) => kept.draft.choices[s.id]) ? kept.draft : startDraft(t);
  });
  const update = useCallback(
    (next: (d: Draft) => Draft) =>
      setDraft((d) => {
        const n = next(d);
        qc.setQueryDefaults(["review-draft"], { gcTime: Infinity });
        qc.setQueryData<Kept>(key(t.id), { revision: t.revision, draft: n });
        return n;
      }),
    [qc, t.id, t.revision],
  );
  return [draft, update];
}
