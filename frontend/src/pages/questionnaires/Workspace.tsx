import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  BookOpen,
  Check,
  CheckCheck,
  Copy,
  Download,
  FileOutput,
  History,
  Keyboard,
  Lock,
  MinusCircle,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent as RKE } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { Badge, type Tone } from "../../components/ui/Badge";
import { Button, buttonClass, IconButton } from "../../components/ui/Button";
import { Alert, EmptyState, ErrorState, KeyboardHint, LoadingBlock, PermissionDenied, Spinner } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Textarea } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { BackLink, ProgressBar } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, newIdempotencyKey, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDateTime, formatNumber } from "../../lib/format";
import { MOD_KEY } from "../../lib/platform";
import type { AnswerVersion, Question, QuestionStatus, Questionnaire } from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { knowledgeApi, knowledgeCan, type Persistence } from "../../lib/knowledge";
import { ExportDialog } from "./ExportDialog";
import { usePageTitle } from "../../lib/title";
import { EditDetailsDialog } from "./EditDetails";
import { GenerationBar, GenerationResultPanel, useGeneration } from "./GenerationPanel";
import { Citations, KnowledgePanel, PersistenceChoice } from "./KnowledgePanel";
import { QUESTIONNAIRES_KEY } from "./List";
import { DueDate } from "./summary";
import { missingChoice, useDrafts, validate, type Draft } from "./useDrafts";

const STATUS: Record<QuestionStatus, { label: string; tone: Tone }> = {
  open: { label: "Open", tone: "neutral" },
  drafted: { label: "Drafted", tone: "info" },
  approved: { label: "Approved", tone: "success" },
  not_applicable: { label: "Not applicable", tone: "neutral" },
  restricted: { label: "Restricted", tone: "warning" },
};
const ORIGIN_LABEL: Record<string, string> = {
  manual: "Manual",
  prefilled: "From the file",
  knowledge_insert: "From knowledge",
  ai_draft: "AI draft",
  ai_draft_edited: "AI draft, edited",
};
const RESOLVED: QuestionStatus[] = ["approved", "not_applicable", "restricted"];

type Filter = "all" | "unresolved" | "open" | "prefilled" | "ai" | "drafted" | "approved" | "closed";
const FILTERS: { id: Filter; label: string; test: (q: Question) => boolean }[] = [
  { id: "all", label: "All", test: () => true },
  { id: "unresolved", label: "Unresolved", test: (q) => !RESOLVED.includes(q.status) },
  { id: "open", label: "Unanswered", test: (q) => q.status === "open" && !q.current },
  { id: "prefilled", label: "From file", test: (q) => q.status === "open" && q.current?.origin === "prefilled" },
  { id: "ai", label: "AI draft", test: (q) => q.status === "drafted" && (q.current?.origin === "ai_draft" || q.current?.origin === "ai_draft_edited") },
  { id: "drafted", label: "Drafted", test: (q) => q.status === "drafted" },
  { id: "approved", label: "Approved", test: (q) => q.status === "approved" },
  { id: "closed", label: "N/A or restricted", test: (q) => q.status === "not_applicable" || q.status === "restricted" },
];

const ROW_H = 84;

function isTyping(el: EventTarget | null): boolean {
  const t = el as HTMLElement | null;
  if (!t) return false;
  return t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName);
}

/** Approvable: has an answer and is waiting for approval (a drafted answer, or a value from the customer's file). */
function approvable(q: Question): boolean {
  return !!q.current && (q.status === "drafted" || (q.status === "open" && q.current.origin === "prefilled"));
}

/** Fills the viewport below the element; measured when it attaches (it isn't there while loading). */
function useFillHeight() {
  const el = useRef<HTMLDivElement | null>(null);
  const [h, setH] = useState<number>();
  const measure = useCallback(() => {
    if (el.current) setH(Math.max(420, window.innerHeight - el.current.getBoundingClientRect().top - 24));
  }, []);
  const ref = useCallback(
    (node: HTMLDivElement | null) => {
      el.current = node;
      measure();
    },
    [measure],
  );
  useEffect(() => {
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [measure]);
  return { ref, h };
}

function SaveStatus({ draft }: { draft?: Draft }) {
  if (!draft) return <span className="inline-flex items-center gap-1 text-xs text-fg-muted"><Check size={12} aria-hidden="true" /> All changes saved</span>;
  if (draft.state === "saving") return <span className="inline-flex items-center gap-1 text-xs text-fg-muted"><Spinner size={12} label="" /> Saving…</span>;
  if (draft.state === "dirty") return <span className="text-xs text-fg-muted">Unsaved changes</span>;
  if (draft.state === "conflict") return <span className="text-xs font-medium text-warning">Changed by someone else</span>;
  return <span className="text-xs font-medium text-danger">Not saved</span>;
}

const HELP: [string[], string][] = [
  [["j"], "Next question"],
  [["k"], "Previous question"],
  [["Enter"], "Edit the answer"],
  [["Esc"], "Back to the list"],
  [["1–9"], "Pick an allowed value"],
  [[MOD_KEY, "Enter"], "Approve"],
  [["x"], "Select for bulk approval"],
  [["Shift", "A"], "Approve selected"],
  [["n"], "Mark not applicable"],
  [["t"], "Mark restricted"],
  [["r"], "Reopen"],
  [["v"], "Version history"],
  [["c"], "Copy the answer"],
  [["/"], "Search"],
  [["?"], "This help"],
];

function VersionsPanel({ question, onRestore, canRestore }: { question: Question; onRestore: (v: AnswerVersion) => void; canRestore: boolean }) {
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
              <span key={i}> · approved{a.bulk ? " in bulk" : ""} {formatDateTime(a.at)}</span>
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

function AddQuestionDialog({ questionnaireId, open, onOpenChange, onAdded }: { questionnaireId: string; open: boolean; onOpenChange: (o: boolean) => void; onAdded: (q: Question) => void }) {
  const [text, setText] = useState("");
  const [section, setSection] = useState("");
  const [followUp, setFollowUp] = useState(true);
  const [key, setKey] = useState(newIdempotencyKey);
  const add = useMutation({
    mutationFn: () =>
      api<Question>(`/api/questionnaires/${questionnaireId}/questions`, {
        method: "POST",
        body: { text: text.trim(), section: section.trim() || null, is_follow_up: followUp },
        idempotencyKey: key,
      }),
    onSuccess: (q) => {
      setText("");
      setSection("");
      setKey(newIdempotencyKey());
      onAdded(q);
      onOpenChange(false);
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim()) add.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Add a question" description="For follow-ups the customer sent separately. Added questions are not written into the customer's file.">
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Field label="Question" error={add.error instanceof ApiError ? add.error.message : null}>
          <Textarea value={text} onChange={(e) => setText(e.target.value)} required autoFocus />
        </Field>
        <Field label="Section" hint="Optional.">
          <Input value={section} onChange={(e) => setSection(e.target.value)} />
        </Field>
        <Checkbox label="This is a follow-up" checked={followUp} onChange={(e) => setFollowUp(e.target.checked)} />
        <div className="mt-2 flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={add.isPending} disabled={!text.trim()}>
            Add
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function AnswerEditor({
  q,
  draft,
  editable,
  locked,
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
      {q.slots.includes("text") && (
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
            className={cn("field-sizing-content min-h-40 leading-relaxed", disabled && "min-h-0! border-border! bg-transparent! text-fg!")}
          />
          <div className="flex justify-between text-xs text-fg-muted">
            {textIssue ? <span className="text-danger" role="alert">{textIssue.message}</span> : <span />}
            <span className="tabular-nums">
              {formatNumber(text.length)}
              {tmax ? ` / ${formatNumber(tmax)}` : ""} characters
            </span>
          </div>
        </div>
      )}
      {q.slots.length === 0 && (
        <p className="text-sm text-fg-muted">
          No answer column is authorized for this question, so nothing is written into the file. You can still record and approve an answer here.
        </p>
      )}
      {q.slots.length === 0 && (
        <Textarea aria-label="Answer" value={text} disabled={disabled} onChange={(e) => onEdit({ text: e.target.value })} className={cn("field-sizing-content min-h-32 leading-relaxed", disabled && "min-h-0! border-border! bg-transparent! text-fg!")} />
      )}
    </div>
  );
}

export function WorkspacePage({ session }: { session: SessionInfo }) {
  const { questionnaireId = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const qc = useQueryClient();
  const toast = useToast();
  const { ref: fillRef, h } = useFillHeight();
  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const choiceRef = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [panel, setPanel] = useState<"details" | "versions" | "knowledge" | "ai">("details");
  const [persistence, setPersistence] = useState<Persistence>("archive_only");
  const [persistTarget, setPersistTarget] = useState<string | null>(null);
  const [persistBase, setPersistBase] = useState<string | null>(null);
  const [help, setHelp] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(false);
  const filter = (params.get("filter") as Filter) || "all";
  // Selection lives in state (updated synchronously) and is mirrored to the URL for reloads and links.
  // Router updates run as transitions, so reading it back from the URL lags behind fast keys.
  const [currentId, setCurrentId] = useState<string | null>(() => params.get("q"));

  const qn = useQuery({ queryKey: ["questionnaire", questionnaireId], queryFn: () => api<Questionnaire>(`/api/questionnaires/${questionnaireId}`) });
  const questions = useQuery({ queryKey: ["questions", questionnaireId], queryFn: () => api<Question[]>(`/api/questionnaires/${questionnaireId}/questions`) });
  usePageTitle(qn.data?.title ?? "Questionnaire");
  const { drafts, draftOf, edit, flush, discard, keepMine, unsaved, putQuestion, blocker } = useDrafts(questionnaireId);

  const editAllowed = can.editAnswers(session);
  const gen = useGeneration(questionnaireId, can.readQuestionnaires(session));
  const approveAllowed = can.approveAnswers(session);
  const open = qn.data?.status === "open";

  const all = questions.data ?? [];
  const visible = useMemo(() => {
    const f = FILTERS.find((x) => x.id === filter) ?? FILTERS[0]!;
    const s = search.trim().toLowerCase();
    // The selected question stays listed after it stops matching the filter (e.g. approved under
    // "Unresolved"), so resolving it doesn't make the selection jump; it drops out once you move on.
    return all.filter(
      (q) =>
        (f.test(q) || q.id === currentId) &&
        (!s ||
          q.text.toLowerCase().includes(s) ||
          q.display_id.toLowerCase().includes(s) ||
          (q.vendor_question_id ?? "").toLowerCase().includes(s) ||
          (q.section ?? "").toLowerCase().includes(s) ||
          (q.current?.text ?? "").toLowerCase().includes(s)),
    );
  }, [all, filter, search, currentId]);
  const counts = useMemo(() => Object.fromEntries(FILTERS.map((f) => [f.id, all.filter(f.test).length])), [all]);
  const index = Math.max(0, visible.findIndex((q) => q.id === currentId));
  const current = visible[index] ?? null;
  // Key repeats must move from where the last key left off, even before React re-renders.
  const posRef = useRef<string | null>(currentId);

  const select = useCallback(
    (id: string | undefined) => {
      if (!id) return;
      const prev = posRef.current;
      posRef.current = id;
      setCurrentId(id);
      if (prev && prev !== id) void flush(prev).catch(() => null);
      setParams(
        (p) => {
          const n = new URLSearchParams(p);
          n.set("q", id);
          return n;
        },
        { replace: true },
      );
    },
    [flush, setParams],
  );
  const setFilter = (f: Filter) =>
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        n.set("filter", f);
        return n;
      },
      { replace: true },
    );

  const virt = useVirtualizer({ count: visible.length, getScrollElement: () => listRef.current, estimateSize: () => ROW_H, overscan: 12 });
  useEffect(() => {
    if (visible.length) virt.scrollToIndex(index, { align: "auto" });
  }, [index, visible.length]);
  useEffect(() => {
    if (!currentId && visible[0]) select(visible[0].id);
  }, [currentId, visible, select]);

  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["questionnaire", questionnaireId] });
    void qc.invalidateQueries({ queryKey: QUESTIONNAIRES_KEY });
  };

  const onFailure = (e: unknown, what: string) => {
    if (e instanceof ApiError && e.status === 409 && e.code === "stale") {
      const theirs = (e.details as { question?: Question } | undefined)?.question;
      if (theirs) putQuestion(theirs);
      toast(`${what}: the question changed meanwhile. Check the current answer and try again.`, "danger");
    } else toast(`${what}: ${e instanceof Error ? e.message : String(e)}`, "danger");
  };

  const approve = useMutation({
    mutationFn: async (q: Question) => {
      // Approve exactly what is on screen (review M4): the draft must save cleanly first. A conflict or a
      // failed save stops here instead of approving the stored (possibly someone else's) version.
      if (draftOf(q.id)) {
        if (draftOf(q.id)!.state === "conflict") throw new ApiError(409, "conflict", "Resolve the conflict with the other edit first.");
        await flush(q.id);
        if (draftOf(q.id)) throw new ApiError(409, "unsaved", "The answer changed while saving. Approve again once it's saved.");
      }
      const fresh = qc.getQueryData<Question[]>(["questions", questionnaireId])?.find((x) => x.id === q.id) ?? q;
      if (!fresh.current) throw new ApiError(422, "no_answer", "There's no answer to approve yet.");
      if (missingChoice(fresh, fresh.current.choice)) throw new ApiError(422, "choice_required", "Pick one of the allowed responses first.");
      if (persistence === "update_existing" && !persistTarget) throw new ApiError(422, "target_required", "Pick the knowledge item to update, or choose another option.");
      return api<{ question: Question }>(`/api/questions/${q.id}/approve`, {
        method: "POST",
        body: { version_id: fresh.current.id, persistence, target_item_id: persistence === "update_existing" ? persistTarget : null,
          target_base_revision_id: persistence === "update_existing" ? persistBase : null,
        },
      });
    },
    onSuccess: (r) => {
      putQuestion(r.question);
      invalidate();
      if (persistence !== "archive_only") toast(`Approved. A knowledge draft was ${persistence === "update_existing" ? "proposed as a new revision" : "created"}; it needs approval in the corpus.`);
      setPersistence("archive_only");
      setPersistTarget(null);
    setPersistBase(null);
      const next = visible.slice(index + 1).find((x) => !RESOLVED.includes(x.status));
      if (next) select(next.id);
    },
    onError: (e) => onFailure(e, "Not approved"),
  });
  const roles = session.person?.roles ?? [];
  const knowledgeRead = knowledgeCan.read(roles);
  const keepAllowed = knowledgeCan.edit(roles);
  useEffect(() => {
    setPersistence("archive_only");
    setPersistTarget(null);
    setPersistBase(null);
  }, [currentId]);
  const insert = useMutation({
    mutationFn: async ({ q, revisionId }: { q: Question; revisionId: string }) => {
      // Insert into exactly what is saved: an unsaved edit is saved first, and a conflict stops here.
      if (draftOf(q.id)) {
        if (draftOf(q.id)!.state === "conflict") throw new ApiError(409, "conflict", "Resolve the conflict with the other edit first.");
        await flush(q.id);
        if (draftOf(q.id)) throw new ApiError(409, "unsaved", "The answer changed while saving. Insert again once it's saved.");
      }
      const fresh = qc.getQueryData<Question[]>(["questions", questionnaireId])?.find((x) => x.id === q.id) ?? q;
      return knowledgeApi.insert(q.id, fresh.current?.id ?? null, [revisionId]) as Promise<{ question: Question }>;
    },
    onSuccess: (r) => {
      putQuestion(r.question);
      invalidate();
      toast("Inserted with a citation. Review the wording before approving.");
    },
    onError: (e) => onFailure(e, "Not inserted"),
  });
  const statusAction = useMutation({
    mutationFn: ({ q, action }: { q: Question; action: "not_applicable" | "restricted" | "reopen" }) =>
      action === "reopen"
        ? api<{ question: Question }>(`/api/questions/${q.id}/reopen`, { method: "POST", body: { revision: q.revision } })
        : api<{ question: Question }>(`/api/questions/${q.id}/status`, { method: "POST", body: { status: action, revision: q.revision } }),
    onSuccess: (r) => {
      putQuestion(r.question);
      invalidate();
    },
    onError: (e) => onFailure(e, "Not changed"),
  });
  const bulk = useMutation({
    mutationFn: async (ids: string[]) => {
      await Promise.allSettled(ids.filter((id) => draftOf(id)).map((id) => flush(id)));
      const byId = new Map((qc.getQueryData<Question[]>(["questions", questionnaireId]) ?? []).map((q) => [q.id, q]));
      // A question whose edit didn't save (conflict, error, still changing) is left out, never approved
      // at its older stored version (review M4).
      const unsavedIds = ids.filter((id) => draftOf(id));
      const items = ids
        .filter((id) => !draftOf(id))
        .map((id) => byId.get(id))
        .filter((q): q is Question => !!q && approvable(q))
        .map((q) => ({ question_id: q.id, version_id: q.current!.id }));
      const local = unsavedIds.map((id) => ({ display_id: byId.get(id)?.display_id, message: "edit not saved", code: "unsaved" }));
      if (!items.length) {
        throw new ApiError(422, "nothing", unsavedIds.length ? "The selected edits haven't saved yet; nothing was approved." : "None of the selected questions has an answer waiting for approval.");
      }
      const r = await api<{ approved: Question[]; skipped: { display_id?: string; message?: string; code: string }[] }>(`/api/questionnaires/${questionnaireId}/approvals`, {
        method: "POST",
        body: { items },
      });
      return { ...r, skipped: [...local, ...r.skipped] };
    },
    onSuccess: (r) => {
      r.approved.forEach(putQuestion);
      setSelected(new Set());
      invalidate();
      toast(
        `${r.approved.length} approved.` + (r.skipped.length ? ` ${r.skipped.length} skipped: ${r.skipped.slice(0, 3).map((s) => `${s.display_id ?? ""} ${(s.message ?? s.code).replace(/\.$/, "")}`).join("; ")}` : ""),
        r.skipped.length ? "info" : "success",
      );
      if (r.skipped.length) void qc.invalidateQueries({ queryKey: ["questions", questionnaireId] });
    },
    onError: (e) => onFailure(e, "Bulk approval failed"),
  });
  const qnAction = useMutation({
    mutationFn: (action: "complete" | "reopen") => api(`/api/questionnaires/${questionnaireId}/${action}`, { method: "POST" }),
    onSuccess: (_r, action) => {
      invalidate();
      toast(action === "complete" ? "Questionnaire marked complete." : "Questionnaire reopened.");
    },
    onError: (e) => {
      const d = e instanceof ApiError ? (e.details as { count?: number } | undefined) : undefined;
      toast(d?.count ? `${d.count} questions are still unresolved. Resolve them first.` : e.message, "danger");
    },
  });

  const copy = (q: Question) => {
    const d = drafts[q.id];
    const value = [d ? d.choice : q.current?.choice, d ? d.text : q.current?.text].filter(Boolean).join("\n\n");
    if (!value) return toast("Nothing to copy yet.", "info");
    void navigator.clipboard?.writeText(value).then(
      () => toast("Answer copied."),
      () => toast("Couldn't reach the clipboard.", "danger"),
    );
  };

  const lockReason = (q: Question): string | null => {
    if (!open) return "This questionnaire is completed. Reopen it to make changes.";
    if (q.status === "approved") return "Approved. Reopen it to edit; the approval then no longer applies.";
    if (q.status === "not_applicable") return "Marked not applicable. Reopen it to answer.";
    if (q.status === "restricted") return "Marked restricted. Reopen it to answer.";
    return null;
  };

  const focusEditor = () => {
    if (textRef.current && !textRef.current.disabled) textRef.current.focus();
    else (choiceRef.current?.querySelector('[tabindex="0"]') as HTMLElement | null)?.focus();
  };

  // Keyboard map. Single keys act only when not typing; Ctrl/⌘+Enter and Esc work everywhere.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (document.querySelector('[role="dialog"]')) return;
      const typing = isTyping(e.target);
      const q = current;
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        if (q && approveAllowed && open && (approvable(q) || drafts[q.id])) {
          e.preventDefault();
          approve.mutate(q);
        }
        return;
      }
      if (e.key === "Escape" && typing) {
        (e.target as HTMLElement).blur();
        listRef.current?.focus();
        return;
      }
      if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
      const go = (d: number) => {
        const at = Math.max(0, visible.findIndex((x) => x.id === posRef.current));
        const next = visible[Math.min(visible.length - 1, Math.max(0, at + d))];
        if (next) select(next.id);
      };
      const k = e.key;
      if (k === "j" || (k === "ArrowDown" && e.target === listRef.current)) {
        e.preventDefault();
        go(1);
      } else if (k === "k" || (k === "ArrowUp" && e.target === listRef.current)) {
        e.preventDefault();
        go(-1);
      } else if (k === "/") {
        e.preventDefault();
        searchRef.current?.focus();
      } else if (k === "?") {
        e.preventDefault();
        setHelp(true);
      } else if (!q) {
        return;
      } else if (k === "Enter" && (e.target === listRef.current || e.target === document.body)) {
        e.preventDefault();
        focusEditor();
      } else if (k === "v") {
        setPanel((p) => (p === "versions" ? "details" : "versions"));
      } else if (k === "c") {
        copy(q);
      } else if (k === "x" && approveAllowed) {
        setSelected((s) => {
          const n = new Set(s);
          if (n.has(q.id)) n.delete(q.id);
          else n.add(q.id);
          return n;
        });
      } else if (k === "A" && e.shiftKey && approveAllowed && selected.size && open) {
        bulk.mutate([...selected]);
      } else if (k === "n" && editAllowed && open && !RESOLVED.includes(q.status)) {
        statusAction.mutate({ q, action: "not_applicable" });
      } else if (k === "t" && editAllowed && open && !RESOLVED.includes(q.status)) {
        statusAction.mutate({ q, action: "restricted" });
      } else if (k === "r" && approveAllowed && open && RESOLVED.includes(q.status)) {
        statusAction.mutate({ q, action: "reopen" });
      } else if (/^[1-9]$/.test(k) && editAllowed && open && !RESOLVED.includes(q.status)) {
        const a = q.constraints.choice?.allowed_values?.[Number(k) - 1];
        if (a && q.slots.includes("choice")) edit(q, { choice: a });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!can.readQuestionnaires(session)) return <PermissionDenied what="questionnaires" />;
  if (qn.error || questions.error)
    return <ErrorState title="Couldn't load this questionnaire" error={qn.error ?? questions.error} onRetry={() => (qn.refetch(), questions.refetch())} />;
  if (!qn.data || !questions.data) return <LoadingBlock label="Loading questionnaire" rows={6} />;

  const q = current;
  const draft = q ? drafts[q.id] : undefined;
  const choiceMissing = !!q && missingChoice(q, draft ? draft.choice : (q.current?.choice ?? null));
  const p = qn.data.progress;
  const selectableVisible = visible.filter(approvable);
  const unresolvedCount = all.filter((x) => !RESOLVED.includes(x.status)).length;

  const listKey = (e: RKE) => {
    if (e.key === " " && current && approveAllowed) {
      e.preventDefault();
      setSelected((s) => {
        const n = new Set(s);
        if (n.has(current.id)) n.delete(current.id);
        else n.add(current.id);
        return n;
      });
    }
  };

  return (
    <div className="flex flex-col gap-4 md:-mx-3 md:-mt-3">
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-96">
          <BackLink to="/questionnaires" label="Questionnaires" />
          <div className="flex items-center gap-2">
            <h1 className="min-w-0 truncate text-lg font-semibold text-fg">{qn.data.title}</h1>
            {can.manageQuestionnaires(session) && (
              <IconButton label="Edit details" icon={<Pencil size={14} aria-hidden="true" />} onClick={() => setEditing(true)} className="h-7 w-7 shrink-0" />
            )}
            {!open && <Badge tone="success">Completed</Badge>}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
            <ProgressBar value={p.resolved} total={p.total} className="w-28" />
            <span className="tabular-nums" aria-live="polite">
              {p.resolved} of {p.total} resolved
            </span>
            {open && qn.data.due_at && <DueDate q={qn.data} />}
            <span className="truncate">{[qn.data.customer_name, qn.data.display_id].filter(Boolean).join(" · ")}</span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {unsaved && (
            <span className="text-xs text-fg-muted" role="status">
              Unsaved changes…
            </span>
          )}
          <Button size="sm" variant="ghost" icon={<Keyboard size={14} aria-hidden="true" />} onClick={() => setHelp(true)}>
            Shortcuts
          </Button>
          <GenerationBar
            questionnaireId={questionnaireId}
            gen={gen}
            current={q ?? null}
            selectedIds={[...selected]}
            unresolvedCount={unresolvedCount}
            open={open}
          />
          {can.exportQuestionnaires(session) && qn.data.has_template && (
            <a href={`/api/questionnaires/${questionnaireId}/original`} className={buttonClass("ghost", "sm")}>
              <Download size={14} aria-hidden="true" /> Original
            </a>
          )}
          {editAllowed && open && (
            <Button size="sm" icon={<Plus size={14} aria-hidden="true" />} onClick={() => setAdding(true)}>
              Add question
            </Button>
          )}
          {can.manageQuestionnaires(session) &&
            (open ? (
              <Button size="sm" onClick={() => qnAction.mutate("complete")} loading={qnAction.isPending} title={unresolvedCount ? `${unresolvedCount} unresolved` : undefined}>
                Mark complete
              </Button>
            ) : (
              <Button size="sm" onClick={() => qnAction.mutate("reopen")} loading={qnAction.isPending}>
                Reopen
              </Button>
            ))}
          {can.exportQuestionnaires(session) && qn.data.has_template && (
            <Button size="sm" variant="primary" icon={<FileOutput size={14} aria-hidden="true" />} onClick={() => setExporting(true)}>
              Export
            </Button>
          )}
        </div>
      </header>

      <div ref={fillRef} style={{ height: h }} className="grid min-h-0 overflow-hidden rounded-lg border border-border bg-surface shadow-card max-md:h-auto! md:grid-cols-[minmax(15rem,21rem)_minmax(0,1fr)] md:grid-rows-[minmax(0,1fr)] xl:grid-cols-[21rem_minmax(0,1fr)_17rem]">
        {/* List */}
        <section aria-label="Question list" className="flex min-h-0 flex-col border-border max-md:h-80 max-md:border-b md:border-r">
          <div className="flex flex-col gap-2.5 border-b border-border p-3">
            <div className="relative">
              <Search size={14} aria-hidden="true" className="absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-muted" />
              <Input ref={searchRef} type="search" aria-label="Search questions" placeholder="Search, or press /" value={search} onChange={(e) => setSearch(e.target.value)} className="h-8 pl-8" />
            </div>
            <div role="group" aria-label="Filter" className="-mx-1 flex flex-wrap gap-x-0.5 gap-y-1">
              {FILTERS.filter((f) => f.id === "all" || f.id === filter || counts[f.id]).map((f) => (
                <button
                  key={f.id}
                  type="button"
                  aria-pressed={filter === f.id}
                  onClick={() => setFilter(f.id)}
                  className={cn(
                    "rounded-sm px-2 py-0.5 text-xs",
                    filter === f.id ? "bg-accent-subtle font-medium text-accent" : "text-fg-muted hover:bg-surface-sunken hover:text-fg",
                  )}
                >
                  {f.label} <span className="tabular-nums">{formatNumber(counts[f.id] ?? 0)}</span>
                </button>
              ))}
            </div>
            {approveAllowed && open && (
              <div className="flex h-8 items-center justify-between gap-2 border-t border-border pt-2 text-xs">
                <button
                  type="button"
                  className="font-medium text-accent hover:underline disabled:font-normal disabled:text-fg-muted disabled:no-underline"
                  disabled={!selectableVisible.length}
                  onClick={() => setSelected(selected.size ? new Set() : new Set(selectableVisible.map((x) => x.id)))}
                >
                  {selected.size ? "Clear selection" : selectableVisible.length ? `Select ${selectableVisible.length} awaiting approval` : "Nothing awaiting approval"}
                </button>
                {selected.size > 0 && (
                  <Button size="sm" variant="primary" className="h-7" icon={<CheckCheck size={12} aria-hidden="true" />} loading={bulk.isPending} onClick={() => bulk.mutate([...selected])}>
                    Approve {selected.size}
                  </Button>
                )}
              </div>
            )}
          </div>
          {visible.length === 0 ? (
            <div className="p-3">
              <EmptyState title={all.length ? "No questions match" : "No questions yet"} description={all.length ? "Change the filter or search." : editAllowed ? "Add a question to start." : undefined} />
            </div>
          ) : (
            <div
              ref={listRef}
              tabIndex={0}
              role="listbox"
              aria-label="Questions"
              aria-activedescendant={current ? `qrow-${current.id}` : undefined}
              onKeyDown={listKey}
              className="min-h-0 flex-1 overflow-auto focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent"
            >
              <div style={{ height: virt.getTotalSize(), position: "relative" }}>
                {virt.getVirtualItems().map((vi) => {
                  const item = visible[vi.index]!;
                  const isCur = item.id === current?.id;
                  const d = drafts[item.id];
                  const st = STATUS[item.status];
                  return (
                    <div
                      key={item.id}
                      id={`qrow-${item.id}`}
                      role="option"
                      aria-selected={isCur}
                      aria-checked={approveAllowed ? selected.has(item.id) : undefined}
                      onClick={() => select(item.id)}
                      style={{ position: "absolute", top: 0, left: 0, right: 0, height: ROW_H, transform: `translateY(${vi.start}px)` }}
                      className={cn(
                        "flex cursor-pointer gap-2.5 border-b border-border px-3 py-2.5",
                        isCur ? "bg-accent-subtle shadow-[inset_3px_0_0_var(--sqp-accent)]" : "hover:bg-surface-sunken",
                      )}
                    >
                      {approveAllowed && (
                        // A visual tick only: selection is exposed as aria-checked on the option, toggled with x or Space.
                        <span
                          aria-hidden="true"
                          onClick={(e) => {
                            e.stopPropagation();
                            if (!approvable(item) || !open) return;
                            setSelected((s) => {
                              const n = new Set(s);
                              if (n.has(item.id)) n.delete(item.id);
                              else n.add(item.id);
                              return n;
                            });
                          }}
                          className={cn(
                            "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-sm border",
                            selected.has(item.id) ? "border-accent bg-accent text-accent-fg" : "border-border-strong",
                            (!approvable(item) || !open) && "invisible",
                          )}
                        >
                          {selected.has(item.id) && <Check size={10} />}
                        </span>
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5 text-xs">
                          <span className="font-medium text-fg-muted tabular-nums">{item.vendor_question_id || item.display_id}</span>
                          <Badge tone={st.tone}>{st.label}</Badge>
                          {item.status === "open" && item.current?.origin === "prefilled" && <Badge tone="neutral">From file</Badge>}
                          {!RESOLVED.includes(item.status) && (item.current?.origin === "ai_draft" || item.current?.origin === "ai_draft_edited") && <Badge tone="accent">{item.current.origin === "ai_draft" ? "AI draft" : "AI, edited"}</Badge>}
                          {gen.byQuestion.get(item.id)?.outcome === "suggested" && !gen.byQuestion.get(item.id)?.applied && <Badge tone="info">Suggestion</Badge>}
                          {gen.byQuestion.get(item.id)?.outcome === "insufficient" && !RESOLVED.includes(item.status) && !item.current && <Badge tone="warning">No knowledge</Badge>}
                          {d && <span className={cn("ml-auto", d.state === "error" || d.state === "conflict" ? "font-medium text-danger" : "text-fg-muted")}>{d.state === "saving" ? "Saving" : d.state === "dirty" ? "Edited" : "Not saved"}</span>}
                        </div>
                        <p className="mt-1 line-clamp-2 text-xs text-fg">{item.text}</p>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>

        {/* Editor */}
        <section aria-label="Answer" className="min-h-0 overflow-auto p-5 md:p-8">
          {!q ? (
            <EmptyState title="Select a question" />
          ) : (
            <div className="mx-auto flex max-w-2xl flex-col gap-5">
              <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
                <span className="font-medium">{q.display_id}</span>
                {q.vendor_question_id && <span>· Customer ID {q.vendor_question_id}</span>}
                {q.section && <span>· {q.section}</span>}
                {q.constraints.required && <Badge tone="warning">Required by the template</Badge>}
                <Badge tone={STATUS[q.status].tone}>{STATUS[q.status].label}</Badge>
                <span className="ml-auto" aria-live="polite">
                  <SaveStatus draft={draft} />
                </span>
              </div>
              <h2 className="-mt-1 text-base leading-relaxed font-semibold whitespace-pre-wrap text-fg">{q.text}</h2>
              {q.guidance && <p className="rounded-md bg-surface-sunken p-3 text-sm whitespace-pre-wrap text-fg-muted">{q.guidance}</p>}
              <AnswerEditor
                q={q}
                draft={draft}
                editable={editAllowed}
                locked={lockReason(q)}
                onEdit={(v) => edit(q, v)}
                onRetry={() => void flush(q.id).catch(() => null)}
                onDiscard={() => discard(q.id)}
                onKeepMine={() => void keepMine(q.id).catch(() => null)}
                textRef={textRef}
                choiceRef={choiceRef}
              />
              <div className="flex flex-wrap items-center gap-2 border-t border-border pt-5">
                {approveAllowed && open && !RESOLVED.includes(q.status) && (
                  <Button
                    variant="primary"
                    icon={<Check size={14} aria-hidden="true" />}
                    onClick={() => approve.mutate(q)}
                    loading={approve.isPending}
                    disabled={
                      !(approvable(q) || draft) ||
                      draft?.state === "conflict" ||
                      choiceMissing ||
                      validate(q, draft ? draft.choice : (q.current?.choice ?? null), draft ? draft.text : (q.current?.text ?? "")).length > 0
                    }
                    aria-describedby={choiceMissing ? "choice-needed" : undefined}
                  >
                    {q.current?.origin === "prefilled" && !draft ? "Approve value from file" : "Approve"} <KeyboardHint keys={[MOD_KEY, "Enter"]} />
                  </Button>
                )}
                {approveAllowed && open && !RESOLVED.includes(q.status) && choiceMissing && (approvable(q) || draft) && (
                  <span id="choice-needed" className="text-sm text-fg-muted">
                    Pick a response to approve.
                  </span>
                )}
                {editAllowed && open && !RESOLVED.includes(q.status) && (
                  <>
                    <Button icon={<MinusCircle size={14} aria-hidden="true" />} onClick={() => statusAction.mutate({ q, action: "not_applicable" })}>
                      Not applicable
                    </Button>
                    <Button icon={<Lock size={14} aria-hidden="true" />} onClick={() => statusAction.mutate({ q, action: "restricted" })}>
                      Restricted
                    </Button>
                  </>
                )}
                {approveAllowed && open && RESOLVED.includes(q.status) && (
                  <Button icon={<RotateCcw size={14} aria-hidden="true" />} onClick={() => statusAction.mutate({ q, action: "reopen" })} loading={statusAction.isPending}>
                    Reopen
                  </Button>
                )}
                <span className="flex-1" />
                <Button size="sm" variant="ghost" icon={<Copy size={14} aria-hidden="true" />} onClick={() => copy(q)}>
                  Copy
                </Button>
                <Button size="sm" variant="ghost" icon={<History size={14} aria-hidden="true" />} onClick={() => setPanel((x) => (x === "versions" ? "details" : "versions"))} aria-pressed={panel === "versions"}>
                  Versions
                </Button>
                {knowledgeRead && (
                  <Button size="sm" variant="ghost" icon={<BookOpen size={14} aria-hidden="true" />} onClick={() => setPanel((x) => (x === "knowledge" ? "details" : "knowledge"))} aria-pressed={panel === "knowledge"}>
                    Knowledge
                  </Button>
                )}
                {gen.byQuestion.has(q.id) && (
                  <Button size="sm" variant="ghost" icon={<Sparkles size={14} aria-hidden="true" />} onClick={() => setPanel((x) => (x === "ai" ? "details" : "ai"))} aria-pressed={panel === "ai"}>
                    AI result
                  </Button>
                )}
              </div>
              {approveAllowed && keepAllowed && open && !RESOLVED.includes(q.status) && (
                <PersistenceChoice
                  value={persistence}
                  onChange={setPersistence}
                  target={persistTarget}
                  onTarget={(id, base) => {
                    setPersistTarget(id);
                    setPersistBase(base);
                  }}
                  answerText={draft ? draft.text : (q.current?.text ?? "")}
                />
              )}
              <Citations citations={q.citations ?? []} disposition={q.citations?.length ? q.disposition : null} />
              {/* On narrow screens the side panel content sits below the editor. */}
              <div className="xl:hidden">
                {panel === "versions" && <VersionsPanel question={q} canRestore={editAllowed && open && !RESOLVED.includes(q.status)} onRestore={(v) => edit(q, { choice: v.choice, text: v.text })} />}
                {panel === "ai" && <GenerationResultPanel questionnaireId={questionnaireId} q={q} gen={gen} canAct={!!gen.status.data?.can_generate && editAllowed && open && !RESOLVED.includes(q.status)} hasLocalDraft={!!draft} />}
                {panel === "knowledge" && knowledgeRead && (
                  <KnowledgePanel questionnaireId={questionnaireId} q={q} canInsert={editAllowed && open && !RESOLVED.includes(q.status)} inserting={insert.isPending} onInsert={(rid) => insert.mutate({ q, revisionId: rid })} />
                )}
              </div>
            </div>
          )}
        </section>

        {/* Details */}
        <aside aria-label="Question details" className="hidden min-h-0 overflow-auto border-l border-border p-5 xl:block">
          {q && (
            <div className="flex flex-col gap-3">
              <div role="group" aria-label="Panel" className="-mx-2 flex gap-1">
                {([...(["details", "versions"] as const), ...(knowledgeRead ? (["knowledge"] as const) : []), "ai"] as const).map((x) => (
                  <button
                    key={x}
                    type="button"
                    aria-pressed={panel === x}
                    onClick={() => setPanel(x)}
                    className={cn("rounded-sm px-2 py-1 text-xs", panel === x ? "bg-accent-subtle font-medium text-accent" : "text-fg-muted hover:bg-surface-sunken hover:text-fg")}
                  >
                    {x === "details" ? "Details" : x === "versions" ? "Versions" : x === "knowledge" ? "Knowledge" : "AI"}
                  </button>
                ))}
              </div>
              {panel === "ai" ? (
                <GenerationResultPanel questionnaireId={questionnaireId} q={q} gen={gen} canAct={!!gen.status.data?.can_generate && editAllowed && open && !RESOLVED.includes(q.status)} hasLocalDraft={!!draft} />
              ) : panel === "knowledge" && knowledgeRead ? (
                <KnowledgePanel questionnaireId={questionnaireId} q={q} canInsert={editAllowed && open && !RESOLVED.includes(q.status)} inserting={insert.isPending} onInsert={(rid) => insert.mutate({ q, revisionId: rid })} />
              ) : panel === "versions" ? (
                <VersionsPanel question={q} canRestore={editAllowed && open && !RESOLVED.includes(q.status)} onRestore={(v) => edit(q, { choice: v.choice, text: v.text })} />
              ) : (
                <dl className="flex flex-col gap-4 text-sm [&_dt]:mb-0.5">
                  <div>
                    <dt className="text-xs text-fg-muted">Written into the file</dt>
                    <dd className="text-fg">{q.slots.length ? q.slots.map((s) => (s === "choice" ? "Response" : "Explanation")).join(" and ") : "Nothing (no authorized column)"}</dd>
                  </div>
                  {q.constraints.choice?.allowed_values && (
                    <div>
                      <dt className="text-xs text-fg-muted">Allowed values ({q.constraints.choice.source === "row" ? "from this row" : "from the template"})</dt>
                      <dd className="text-fg">{q.constraints.choice.allowed_values.join(", ")}</dd>
                    </div>
                  )}
                  {q.constraints.text?.max_length && (
                    <div>
                      <dt className="text-xs text-fg-muted">Maximum length</dt>
                      <dd className="text-fg">{q.constraints.text.max_length} characters</dd>
                    </div>
                  )}
                  <div>
                    <dt className="text-xs text-fg-muted">Current answer</dt>
                    <dd className="text-fg">
                      {q.current ? `v${q.current.version} · ${(ORIGIN_LABEL[q.current.origin] ?? q.current.origin).toLowerCase()}` : "None"}
                      {q.current?.created_at && <span className="block text-xs text-fg-muted">{formatDateTime(q.current.created_at)}</span>}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-fg-muted">Row in the file</dt>
                    <dd className="text-fg">{q.ordinal >= 1_000_000 ? "Added in the app" : formatNumber(q.ordinal + 1)}</dd>
                  </div>
                  {qn.data.source && (
                    <div className="border-t border-border pt-4">
                      <dt className="text-xs text-fg-muted">Source file</dt>
                      <dd className="break-words text-fg">
                        {qn.data.source.filename}
                        <span className="block text-xs text-fg-muted">
                          {qn.data.source.template_label} · structure v{qn.data.source.mapping_version} · {qn.data.source.encoding_label}
                        </span>
                      </dd>
                    </div>
                  )}
                </dl>
              )}
            </div>
          )}
        </aside>
      </div>

      <Dialog
        open={blocker.state === "blocked"}
        onOpenChange={(o) => !o && blocker.reset?.()}
        title="Leave without the unsaved edit?"
        description="An edit on this page couldn't be saved (it failed or conflicts with someone else's). Leaving discards it."
        footer={
          <>
            <Button variant="primary" onClick={() => blocker.reset?.()}>
              Stay on this page
            </Button>
            <Button variant="danger" onClick={() => blocker.proceed?.()}>
              Leave and discard
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg-muted">Questions with the edit: {Object.entries(drafts).filter(([, d]) => d.state === "error" || d.state === "conflict").map(([id]) => all.find((x) => x.id === id)?.display_id ?? "").join(", ")}</p>
      </Dialog>
      <Dialog open={help} onOpenChange={setHelp} title="Keyboard shortcuts">
        <dl className="grid grid-cols-[auto_1fr] items-center gap-x-5 gap-y-2 text-sm">
          {HELP.map(([keys, label]) => (
            <div key={label} className="contents">
              <dt>
                <KeyboardHint keys={keys} />
              </dt>
              <dd className="text-fg">{label}</dd>
            </div>
          ))}
        </dl>
      </Dialog>
      {exporting && <ExportDialog questionnaire={qn.data} session={session} open={exporting} onOpenChange={setExporting} onGoTo={(id) => { setExporting(false); setFilter("all"); select(id); }} />}
      {editing && (
        <EditDetailsDialog
          questionnaire={qn.data}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            invalidate();
          }}
        />
      )}
      <AddQuestionDialog
        questionnaireId={questionnaireId}
        open={adding}
        onOpenChange={setAdding}
        onAdded={(nq) => {
          qc.setQueryData<Question[]>(["questions", questionnaireId], (xs) => [...(xs ?? []), nq]);
          invalidate();
          setFilter("all");
          select(nq.id);
        }}
      />
    </div>
  );
}
