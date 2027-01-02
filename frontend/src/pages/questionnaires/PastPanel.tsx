import { useQuery } from "@tanstack/react-query";
import { Copy, CornerDownLeft } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Input } from "../../components/ui/Form";
import { useToast } from "../../components/ui/Toast";
import { formatMonth, plural } from "../../lib/format";
import { marked } from "../../lib/highlight";
import { HISTORY_KEY, historyApi, type PastGroup } from "../../lib/history";
import type { Question } from "../../lib/questionnaires";
import { decisionLabel, decisionLink } from "../../lib/search";
import { pastText } from "../history/HistorySearch";

/** What customers were told when they asked something like this. A record, so it is never cited and never
 *  used without a person: taking one over makes it that person's own unapproved draft. */
export function PastPanel({ q, canUse, onUse }: { q: Question; canUse: boolean; onUse: (h: PastGroup) => void }) {
  const toast = useToast();
  const [words, setWords] = useState("");
  const typed = useDeferredValue(words.trim());
  const r = useQuery({
    queryKey: [...HISTORY_KEY, "search", "like", typed || q.text],
    queryFn: () => historyApi.grouped({ q: typed || q.text, closest: !typed, limit: 8 }),
    staleTime: 60_000,
  });
  return (
    <section aria-label="Past answers to this question" className="flex flex-col gap-3">
      <Input type="search" value={words} onChange={(e) => setWords(e.target.value)} placeholder="Search past answers" aria-label="Search past answers" />
      {r.isLoading && <LoadingBlock label="Looking through past answers" rows={3} />}
      {r.error && <ErrorState title="Couldn't search past answers" error={r.error} onRetry={() => r.refetch()} />}
      {r.data && (
        <p className="text-xs text-fg-muted">{r.data.items.length
            ? typed || r.data.asked_before
              ? "What was said before. Check that it is still true."
              : "Nobody asked quite this before. The nearest answers:"
            : typed
              ? "Nothing matches."
              : "Nothing like this was asked before."}</p>
      )}
      <ul className="flex flex-col divide-y divide-border">
        {r.data?.items.map((h) => {
          const d = decisionLabel(h.decision);
          return (
            <li key={h.answer_version_id} className="py-3 first:pt-0">
              <p className="text-xs text-fg-muted">{h.question}</p>
              <p className="mt-1 text-sm whitespace-pre-wrap text-fg">{marked(pastText(h), typed)}</p>
              <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
                <span>{[h.questionnaires > 1 ? plural(h.questionnaires, "questionnaire") : (h.customer ?? "1 questionnaire"), h.date && formatMonth(h.date)].filter(Boolean).join(", ")}</span>
                {h.restricted && <Badge tone="warning">Restricted</Badge>}
                {d && h.decision && (
                  <Link to={decisionLink(h.decision)}>
                    <Badge tone={d.tone}>{d.label}</Badge>
                  </Link>
                )}
              </p>
              <div className="mt-2 flex items-center gap-1">
                {canUse && !h.restricted && (
                  <Button size="sm" icon={<CornerDownLeft size={12} aria-hidden="true" />} onClick={() => onUse(h)}>
                    Start from this
                  </Button>
                )}
                <IconButton
                  label="Copy this answer"
                  className="h-8 w-8"
                  icon={<Copy size={13} aria-hidden="true" />}
                  onClick={() => void navigator.clipboard?.writeText(pastText(h)).then(() => toast("Copied."))}
                />
              </div>
            </li>
          );
        })}
      </ul>
      {!!r.data?.items.length && (
        <Link to={`/past-answers?q=${encodeURIComponent(typed || q.text)}`} className="text-xs text-fg-muted underline underline-offset-2 hover:text-fg">
          Search all past answers
        </Link>
      )}
    </section>
  );
}
