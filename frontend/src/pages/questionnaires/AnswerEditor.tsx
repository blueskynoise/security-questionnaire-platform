import { Lock, RotateCcw } from "lucide-react";
import { Button } from "../../components/ui/Button";
import { Alert } from "../../components/ui/Feedback";
import { Input, Textarea } from "../../components/ui/Form";
import { cn } from "../../lib/cn";
import { formatNumber } from "../../lib/format";
import type { Question } from "../../lib/questionnaires";
import { validate, type Draft } from "./useDrafts";

/** Questions added in the app to an imported questionnaire sort after every row of its file. */
export const FOLLOW_UP_ORDINAL = 1_000_000;

export function AnswerEditor({
  q,
  draft,
  editable,
  locked,
  hasTemplate,
  onEdit,
  onRetry,
  onDiscard,
  onKeepMine,
  textRef,
  choiceRef,
}: {
  q: Question;
  draft?: Draft;
  editable: boolean;
  locked: string | null;
  hasTemplate: boolean;
  onEdit: (v: { choice?: string | null; text?: string }) => void;
  onRetry: () => void;
  onDiscard: () => void;
  onKeepMine: () => void;
  textRef: React.RefObject<HTMLTextAreaElement | null>;
  choiceRef: React.RefObject<HTMLDivElement | null>;
}) {
  const choice = draft ? draft.choice : (q.current?.choice ?? null);
  const text = draft ? draft.text : (q.current?.text ?? "");
  const issues = validate(q, choice, text);
  const allowed = q.constraints.choice?.allowed_values ?? null;
  const tmax = q.constraints.text?.max_length;
  const disabled = !editable || !!locked;
  const choiceIssue = issues.find((i) => i.slot === "choice");
  const textIssue = issues.find((i) => i.slot === "text");
  return (
    <div className="flex flex-col gap-5">
      {draft?.state === "conflict" && (
        <div role="alert" className="rounded-md bg-warning-bg p-4 text-sm">
          <p className="font-semibold text-fg">Someone else saved a different answer while you were editing.</p>
          <div className="mt-2 grid gap-3 sm:grid-cols-2">
            <div>
              <p className="text-xs font-medium text-fg-muted">Their version</p>
              {draft.theirs?.current?.choice && <p className="font-medium">{draft.theirs.current.choice}</p>}
              <p className="whitespace-pre-wrap">{draft.theirs?.current?.text || <span className="text-fg-muted">(empty)</span>}</p>
            </div>
            <div>
              <p className="text-xs font-medium text-fg-muted">Your version (not saved)</p>
              {draft.choice && <p className="font-medium">{draft.choice}</p>}
              <p className="whitespace-pre-wrap">{draft.text || <span className="text-fg-muted">(empty)</span>}</p>
            </div>
          </div>
          <div className="mt-2 flex gap-2">
            <Button size="sm" variant="primary" onClick={onKeepMine}>
              Save mine on top of theirs
            </Button>
            <Button size="sm" onClick={onDiscard}>
              Use theirs
            </Button>
          </div>
        </div>
      )}
      {draft?.state === "error" && (
        <div role="alert" className="flex items-start justify-between gap-3 rounded-md bg-danger-bg p-4 text-sm">
          <p>
            <span className="font-semibold">Not saved.</span> {draft.error} Your text is kept here.
          </p>
          <Button size="sm" onClick={onRetry} icon={<RotateCcw size={12} aria-hidden="true" />}>
            Retry
          </Button>
        </div>
      )}
      {q.current?.origin === "prefilled" && q.status === "open" && !draft && (
        <Alert tone="info">This value was already in the customer's file. It isn't approved: approve it as it is, or edit it.</Alert>
      )}
      {locked && (
        <p className="flex items-center gap-2 text-sm text-fg-muted">
          <Lock size={14} aria-hidden="true" className="shrink-0" /> {locked}
        </p>
      )}

      {q.slots.includes("choice") && (
        <fieldset className="flex flex-col gap-1.5">
          <legend className="mb-1 text-sm font-medium text-fg">Response</legend>
          {allowed?.length ? (
            <div ref={choiceRef} role="radiogroup" aria-label="Response" aria-invalid={!!choiceIssue || undefined} className="flex flex-wrap gap-1.5">
              {allowed.map((a, i) => {
                const on = choice === a;
                return (
                  <button
                    key={a}
                    type="button"
                    role="radio"
                    aria-checked={on}
                    disabled={disabled}
                    tabIndex={on || (!choice && i === 0) ? 0 : -1}
                    onClick={() => onEdit({ choice: on ? null : a })}
                    onKeyDown={(e) => {
                      const d = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
                      if (!d) return;
                      e.preventDefault();
                      const next = allowed[(i + d + allowed.length) % allowed.length]!;
                      onEdit({ choice: next });
                      (e.currentTarget.parentElement?.children[(i + d + allowed.length) % allowed.length] as HTMLElement | undefined)?.focus();
                    }}
                    className={cn(
                      "inline-flex h-9 items-center gap-2 rounded-md border px-3.5 text-sm disabled:cursor-not-allowed",
                      on ? "border-accent bg-accent-subtle font-medium text-fg" : "border-border-strong bg-surface text-fg enabled:hover:bg-surface-sunken disabled:text-fg-muted",
                    )}
                  >
                    {i < 9 && <kbd className="font-sans text-2xs text-fg-muted">{i + 1}</kbd>}
                    {a}
                  </button>
                );
              })}
            </div>
          ) : (
            <Input aria-label="Response" value={choice ?? ""} disabled={disabled} onChange={(e) => onEdit({ choice: e.target.value || null })} className="max-w-sm" />
          )}
          {choice && allowed?.length && !allowed.includes(choice) && !choiceIssue && (
            <p className="text-xs text-fg-muted">Stored as “{choice}”.</p>
          )}
          {choiceIssue && <p className="text-xs text-danger" role="alert">{choiceIssue.message}</p>}
        </fieldset>
      )}
      {(q.slots.includes("text") || q.slots.length === 0) && (
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`answer-${q.id}`} className="text-sm font-medium text-fg">
            {q.slots.includes("choice") ? "Explanation" : "Answer"}
          </label>
          <Textarea
            id={`answer-${q.id}`}
            ref={textRef}
            value={text}
            disabled={disabled}
            onChange={(e) => onEdit({ text: e.target.value })}
            aria-invalid={!!textIssue || undefined}
            className={cn("field-sizing-content min-h-32 leading-relaxed", disabled && "min-h-0! border-border! bg-transparent! text-fg!")}
          />
          <div className="flex justify-between gap-3 text-xs text-fg-muted">
            {textIssue ? (
              <span className="text-danger" role="alert">
                {textIssue.message}
              </span>
            ) : hasTemplate && q.slots.length === 0 ? (
              // Only a file-based questionnaire has anywhere to write; a manual one never shows this.
              <span>{q.ordinal >= FOLLOW_UP_ORDINAL ? "A follow-up: kept here, not written into the customer's file." : "Kept here only. No answer column is chosen for this question, so the file keeps its original value."}</span>
            ) : (
              <span />
            )}
            {(tmax || text.length > 0) && (
              <span className="shrink-0 tabular-nums">
                {formatNumber(text.length)}
                {tmax ? ` / ${formatNumber(tmax)}` : ""} characters
              </span>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
