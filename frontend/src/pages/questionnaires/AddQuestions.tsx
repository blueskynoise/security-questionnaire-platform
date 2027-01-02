import { useMutation } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { Button } from "../../components/ui/Button";
import { Alert } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Textarea } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { api, ApiError, newIdempotencyKey } from "../../lib/api";
import { parseQuestions } from "../../lib/pasteQuestions";
import type { Question } from "../../lib/questionnaires";

/** Type one question or paste many. What was understood is listed before anything is added. */
export function AddQuestionsDialog({
  questionnaireId,
  hasTemplate,
  sections,
  open,
  onOpenChange,
  onAdded,
}: {
  questionnaireId: string;
  /** An imported questionnaire only takes follow-ups: its own questions come from the file. */
  hasTemplate: boolean;
  sections: string[];
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onAdded: (qs: Question[]) => void;
}) {
  const [text, setText] = useState("");
  const [section, setSection] = useState("");
  const [asOne, setAsOne] = useState(false);
  const [key, setKey] = useState(newIdempotencyKey);
  const lines = text.trim().split("\n").length;
  const parsed = useMemo(
    () => (asOne && text.trim() ? [{ text: text.trim(), section: null, vendor_question_id: null }] : parseQuestions(text)),
    [text, asOne],
  );
  const add = useMutation({
    mutationFn: () =>
      api<{ questions: Question[] }>(`/api/questionnaires/${questionnaireId}/questions/bulk`, {
        method: "POST",
        body: { questions: parsed.map((q) => ({ ...q, section: q.section ?? (section.trim() || null) })), is_follow_up: hasTemplate },
        idempotencyKey: key,
      }),
    onSuccess: (r) => {
      setText("");
      setSection("");
      setAsOne(false);
      onAdded(r.questions);
      onOpenChange(false);
    },
    onSettled: () => setKey(newIdempotencyKey()),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (parsed.length) add.mutate();
  };
  const named = new Set(parsed.map((q) => q.section).filter(Boolean)).size;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      wide
      title={hasTemplate ? "Add follow-up questions" : "Add questions"}
      description={hasTemplate ? "For questions the customer sent separately. They are answered here and never written into the customer's file." : "Type one question, or paste a list or rows copied from a spreadsheet."}
    >
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Field label="Questions" error={add.error instanceof ApiError ? add.error.message : null}>
          <Textarea value={text} onChange={(e) => setText(e.target.value)} required autoFocus placeholder={"One question per line"} className="field-sizing-content max-h-64 min-h-28" />
        </Field>
        {lines > 1 && <Checkbox label="This is one question that spans several lines" checked={asOne} onChange={(e) => setAsOne(e.target.checked)} />}
        <Field label="Section" hint={named ? "Used for questions without a heading of their own." : "Optional."}>
          <Input value={section} onChange={(e) => setSection(e.target.value)} list="known-sections" />
        </Field>
        <datalist id="known-sections">
          {sections.filter(Boolean).map((s) => (
            <option key={s} value={s} />
          ))}
        </datalist>
        {parsed.length > 1 && (
          <div>
            <p className="mb-1.5 text-sm font-medium text-fg" aria-live="polite">
              {parsed.length} questions{named > 0 && ` in ${named} ${named === 1 ? "section" : "sections"}`}
            </p>
            <ol tabIndex={0} aria-label="Questions to add" className="max-h-56 overflow-auto rounded-md border border-border text-sm">
              {parsed.slice(0, 200).map((q, i) => (
                <li key={i} className="border-b border-border px-3 py-2 last:border-b-0">
                  {q.section && q.section !== parsed[i - 1]?.section && <p className="mb-1 text-xs font-medium text-fg-muted">{q.section}</p>}
                  {q.vendor_question_id && <span className="mr-2 text-xs text-fg-muted tabular-nums">{q.vendor_question_id}</span>}
                  <span className="text-fg">{q.text}</span>
                </li>
              ))}
            </ol>
            {parsed.length > 200 && <p className="mt-1 text-xs text-fg-muted">The first 200 are shown. All {parsed.length} will be added.</p>}
          </div>
        )}
        {parsed.length > 2000 && <Alert tone="warning">Add up to 2,000 questions at a time.</Alert>}
        <div className="flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={add.isPending} disabled={!parsed.length || parsed.length > 2000}>
            {parsed.length > 1 ? `Add ${parsed.length} questions` : "Add question"}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
