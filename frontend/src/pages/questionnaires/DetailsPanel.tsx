import { useQuery } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import { AiAccessLine } from "../../components/AiReadiness";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { api } from "../../lib/api";
import { formatDateTime, formatNumber } from "../../lib/format";
import type { AnswerVersion, Question, Questionnaire } from "../../lib/questionnaires";
import { FOLLOW_UP_ORDINAL } from "./AnswerEditor";

const ORIGIN_LABEL: Record<string, string> = {
  manual: "Written here",
  prefilled: "From the file",
  knowledge_insert: "From the library",
  ai_draft: "AI draft",
  ai_draft_edited: "AI draft, edited",
};

function Versions({ question, onRestore, canRestore }: { question: Question; onRestore: (v: AnswerVersion) => void; canRestore: boolean }) {
  const versions = useQuery({
    queryKey: ["versions", question.id, question.revision],
    queryFn: () => api<AnswerVersion[]>(`/api/questions/${question.id}/versions`),
  });
  if (versions.isLoading) return <LoadingBlock label="Loading versions" rows={2} />;
  if (versions.error) return <ErrorState title="Couldn't load versions" error={versions.error} onRetry={() => versions.refetch()} />;
  if (!versions.data?.length) return <p className="text-sm text-fg-muted">No answer yet.</p>;
  return (
    <ol className="flex flex-col gap-3">
      {versions.data.map((v) => (
        <li key={v.id} className="rounded-md border border-border p-3 text-sm">
          <div className="mb-1 flex flex-wrap items-center gap-1.5">
            <span className="font-medium text-fg">v{v.version}</span>
            <Badge tone={v.origin.startsWith("ai_") ? "accent" : "neutral"}>{ORIGIN_LABEL[v.origin] ?? v.origin}</Badge>
            {v.id === question.approved_version_id && <Badge tone="success">Approved</Badge>}
            {v.id === question.current?.id && <Badge tone="info">Current</Badge>}
          </div>
          {v.choice && <p className="font-medium text-fg">{v.choice}</p>}
          <p className="line-clamp-4 whitespace-pre-wrap text-fg">{v.text || <span className="text-fg-muted">(no text)</span>}</p>
          <p className="mt-1 text-xs text-fg-muted">
            {v.created_at && formatDateTime(v.created_at)}
            {(v.approvals ?? []).map((a, i) => (
              <span key={i}>
                {" "}
                · approved{a.bulk ? " in bulk" : ""} {formatDateTime(a.at)}
              </span>
            ))}
          </p>
          {canRestore && v.id !== question.current?.id && (
            <Button size="sm" variant="ghost" className="mt-1" icon={<RotateCcw size={12} aria-hidden="true" />} onClick={() => onRestore(v)}>
              Use this text
            </Button>
          )}
        </li>
      ))}
    </ol>
  );
}

/** Version history, and how the question maps to the customer's file when there is one. */
export function DetailsPanel({ q, qn, showAccess, canRestore, onRestore }: { q: Question; qn: Questionnaire; showAccess: boolean; canRestore: boolean; onRestore: (v: AnswerVersion) => void }) {
  const fromFile = qn.has_template && q.ordinal < FOLLOW_UP_ORDINAL;
  const facts: [string, React.ReactNode][] = [
    ["Question", [q.display_id, q.vendor_question_id && `customer's ${q.vendor_question_id}`].filter(Boolean).join(" · ")],
  ];
  const allowed = q.constraints.choice?.allowed_values;
  if (allowed?.length) facts.push([`Allowed responses${q.constraints.choice!.source === "row" ? " for this row" : ""}`, allowed.join(", ")]);
  if (q.constraints.text?.max_length) facts.push(["Maximum length", `${formatNumber(q.constraints.text.max_length)} characters`]);
  if (fromFile) {
    facts.push(["Written into", q.slots.length ? q.slots.map((s) => (s === "choice" ? "the response column" : "the explanation column")).join(" and ") : "Nothing: no answer column is chosen"]);
    facts.push(["Row in the file", formatNumber(q.ordinal + 1)]);
  }
  if (qn.source)
    facts.push([
      "Source file",
      <>
        {qn.source.filename}
        <span className="block text-xs text-fg-muted">{[qn.source.template_label, qn.source.mapping_version && `structure v${qn.source.mapping_version}`, qn.source.encoding_label].filter(Boolean).join(" · ")}</span>
      </>,
    ]);
  return (
    <section aria-label="Details and versions" className="flex flex-col gap-5">
      <div>
        <h3 className="mb-2 text-xs font-medium text-fg-muted">Versions of this answer</h3>
        <Versions question={q} canRestore={canRestore} onRestore={onRestore} />
      </div>
      <dl className="flex flex-col gap-3 border-t border-border pt-4 text-sm [&_dt]:mb-0.5">
        {facts.map(([k, v]) => (
          <div key={k}>
            <dt className="text-xs text-fg-muted">{k}</dt>
            <dd className="break-words text-fg">{v}</dd>
          </div>
        ))}
      </dl>
      {showAccess && <AiAccessLine kind="questionnaire" id={qn.id} title={qn.title} />}
    </section>
  );
}
