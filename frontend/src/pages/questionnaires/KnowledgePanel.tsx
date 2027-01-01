import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, BookOpen, Plus } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { DisclosureBadge } from "../../components/domain/Badges";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Input, Select } from "../../components/ui/Form";
import {
  KNOWLEDGE_KEY,
  knowledgeApi,
  PERSISTENCE_LABELS,
  type Citation,
  type Persistence,
} from "../../lib/knowledge";
import type { Question } from "../../lib/questionnaires";

/** Approved knowledge eligible for this questionnaire, ranked against the question (by shared words, or by
 * meaning when semantic retrieval is enabled on the server).
 *  Every check happens on the server (retrieval.for_questionnaire); inserting re-checks it. */
export function KnowledgePanel({
  questionnaireId,
  q,
  canInsert,
  inserting,
  onInsert,
}: {
  questionnaireId: string;
  q: Question;
  canInsert: boolean;
  inserting: boolean;
  onInsert: (revisionId: string) => void;
}) {
  const [query, setQuery] = useState("");
  const text = query.trim() || q.text;
  const r = useQuery({
    queryKey: [...KNOWLEDGE_KEY, "for-questionnaire", questionnaireId, text],
    queryFn: () => knowledgeApi.forQuestionnaire(questionnaireId, text),
  });
  const [showIneligible, setShowIneligible] = useState(false);
  const cited = new Set((q.citations ?? []).map((c) => c.revision_id));
  return (
    <section aria-label="Knowledge for this question" className="flex flex-col gap-2">
      <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search other words" aria-label="Search knowledge" />
      <p className="text-xs text-fg-muted">
        Only approved, current items that this questionnaire's customer, NDA and scope allow are listed. Use does not reconfirm an item.
      </p>
      {r.isLoading && <LoadingBlock label="Finding knowledge" rows={3} />}
      {r.error && <ErrorState title="Couldn't load knowledge" error={r.error} onRetry={() => r.refetch()} />}
      {r.data && r.data.eligible.length === 0 && (
        <p className="text-sm text-fg-muted">
          No eligible knowledge matches. Answer manually; when you approve, you can keep the answer for reuse.
        </p>
      )}
      <ul className="flex flex-col gap-2">
        {r.data?.eligible.slice(0, 8).map((s) => (
          <li key={s.revision_id} className="rounded-md border border-border p-2 text-sm">
            <div className="mb-1 flex flex-wrap items-center gap-1.5 text-xs text-fg-muted">
              <Link className="font-mono text-accent underline" to={`/corpus?item=${s.item_id}`}>
                {s.display_id}
              </Link>
              <DisclosureBadge level={s.disclosure} />
            </div>
            <p className="whitespace-pre-wrap text-fg">{s.statement}</p>
            {s.limitations && <p className="mt-1 text-xs text-fg-muted">Limitations: {s.limitations}</p>}
            {canInsert && (
              <Button
                size="sm"
                className="mt-2"
                icon={<Plus size={12} aria-hidden="true" />}
                disabled={inserting || cited.has(s.revision_id)}
                onClick={() => onInsert(s.revision_id)}
              >
                {cited.has(s.revision_id) ? "Already cited" : "Insert"}
              </Button>
            )}
          </li>
        ))}
      </ul>
      {(r.data?.ineligible.length ?? 0) > 0 && (
        <div>
          <Button size="sm" variant="ghost" aria-expanded={showIneligible} onClick={() => setShowIneligible((v) => !v)}>
            {showIneligible ? "Hide" : "Show"} {r.data!.ineligible.length} not usable here
          </Button>
          {showIneligible && (
            <ul className="mt-1 flex flex-col gap-1">
              {r.data!.ineligible.slice(0, 10).map((s) => (
                <li key={s.revision_id} className="rounded-md border border-dashed border-border p-2 text-xs">
                  <span className="font-mono text-fg-muted">{s.display_id}</span> <span className="text-fg">{s.statement}</span>
                  <span className="mt-1 flex items-start gap-1 text-warning">
                    <AlertTriangle size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
                    {s.labels.join("; ")}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

const DISPOSITION_LABELS: Record<string, string> = {
  answered_from_knowledge: "From knowledge",
  answered_by_composition: "Composed from knowledge",
  answered_manually: "Manual",
  not_applicable: "Not applicable",
  restricted: "Restricted",
};

export function Citations({ citations, disposition }: { citations: Citation[]; disposition?: string | null }) {
  if (!citations.length) return null;
  return (
    <div className="flex flex-col gap-1 rounded-md border border-border bg-surface-sunken p-2 text-xs">
      <span className="flex items-center gap-1.5 font-medium text-fg">
        <BookOpen size={12} aria-hidden="true" /> Cites
        {disposition && <Badge tone="info">{DISPOSITION_LABELS[disposition] ?? disposition}</Badge>}
      </span>
      <ul className="flex flex-col gap-0.5">
        {citations.map((c) => (
          <li key={c.revision_id} className="text-fg-muted">
            <Link className="font-mono text-accent underline" to={`/corpus?item=${c.item_id}`}>
              {c.display_id}
            </Link>{" "}
            revision {c.rev}
            {!c.current && <span className="ml-1 text-warning">· no longer the approved revision: approval will be refused</span>}
          </li>
        ))}
      </ul>
      <span className="text-fg-muted">A citation stays only while its statement is still in the answer word for word.</span>
    </div>
  );
}

/** How a completed answer is kept. Archive-only is the default and creates nothing. */
export function PersistenceChoice({
  value,
  onChange,
  target,
  onTarget,
  answerText,
}: {
  value: Persistence;
  onChange: (v: Persistence) => void;
  target: string | null;
  /** The item to update and the revision the operator saw; a later edit makes approval conflict. */
  onTarget: (id: string | null, baseRevisionId: string | null) => void;
  answerText: string;
}) {
  const related = useQuery({
    queryKey: [...KNOWLEDGE_KEY, "related", answerText],
    queryFn: () => knowledgeApi.related(answerText),
    enabled: value === "update_existing" && answerText.trim().length >= 3,
  });
  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="flex items-center gap-1.5 text-xs text-fg-muted">
        On approval
        <Select value={value} onChange={(e) => onChange(e.target.value as Persistence)} className="h-7 w-56 text-xs" title={PERSISTENCE_LABELS[value].hint}>
          {(Object.keys(PERSISTENCE_LABELS) as Persistence[]).map((p) => (
            <option key={p} value={p}>
              {PERSISTENCE_LABELS[p].label}
            </option>
          ))}
        </Select>
      </label>
      {value === "update_existing" && (
        <Select value={target ?? ""} onChange={(e) => {
            const picked = related.data?.items.find((i) => i.id === e.target.value);
            onTarget(picked?.id ?? null, picked?.latest_revision_id ?? null);
          }} className="h-7 w-72 text-xs" aria-label="Item to update">
          <option value="">{related.isLoading ? "Finding similar items…" : "Pick the item to update"}</option>
          {related.data?.items.map((i) => (
            <option key={i.id} value={i.id}>
              {i.display_id}: {i.statement.slice(0, 70)}
            </option>
          ))}
        </Select>
      )}
      {value !== "archive_only" && <span className="text-xs text-fg-muted">{PERSISTENCE_LABELS[value].hint}</span>}
    </div>
  );
}
