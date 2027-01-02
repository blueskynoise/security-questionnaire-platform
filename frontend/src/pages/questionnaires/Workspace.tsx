import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  ChevronUp,
  CircleCheck,
  Copy,
  Download,
  FileOutput,
  Keyboard,
  ListPlus,
  Lock,
  MinusCircle,
  MoreHorizontal,
  PanelLeft,
  PanelRight,
  Pencil,
  RotateCcw,
  Sparkles,
  Undo2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { EmptyState, ErrorState, KeyboardHint, LoadingBlock, PermissionDenied, Spinner } from "../../components/ui/Feedback";
import { Menu } from "../../components/ui/Menu";
import { Dialog } from "../../components/ui/Overlay";
import { ProgressBar } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { useAddress } from "../../lib/address";
import { api, ApiError, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { isTyping } from "../../lib/keys";
import type { Run } from "../../lib/generation";
import type { PastGroup } from "../../lib/history";
import { knowledgeApi, knowledgeCan, type Persistence } from "../../lib/knowledge";
import { MOD_KEY } from "../../lib/platform";
import { usePref } from "../../lib/prefs";
import type { Question, Questionnaire } from "../../lib/questionnaires";
import { rememberPlace } from "../../lib/recent";
import { can } from "../../lib/session";
import { usePageTitle } from "../../lib/title";
import { AddQuestionsDialog } from "./AddQuestions";
import { AnswerEditor } from "./AnswerEditor";
import { DetailsPanel } from "./DetailsPanel";
import { EditDetailsDialog } from "./EditDetails";
import { pastText } from "../history/HistorySearch";
import { ExportDialog } from "./ExportDialog";
import { AiResult, GenerationBar, useGeneration } from "./GenerationPanel";
import { Citations, KnowledgePanel, PersistenceChoice } from "./KnowledgePanel";
import { PastPanel } from "./PastPanel";
import { QUESTIONNAIRES_KEY } from "./List";
import { backToList, QuestionList, STATUS } from "./QuestionList";
import { DueDate } from "./summary";
import { missingChoice, useDrafts, validate, type Draft } from "./useDrafts";
import { approvable, FILTERS, isResolved, nextUnresolved, resolveView, sectionProgress, viewKey, type Filter, type View } from "./view";

type Mark = "not_applicable" | "restricted";
const MARK: Record<Mark, string> = { not_applicable: "not applicable", restricted: "restricted" };

/** Text entry, where single-key shortcuts must not act. Radio buttons and tick boxes don't take text. */
/** Something Enter already activates. Everywhere else on the page Enter edits the current question. */
const takesEnter = (el: EventTarget | null) => !!(el as HTMLElement | null)?.closest?.("a,button,summary,input,select,textarea,[role=menuitem],[role=menu]");

function SaveStatus({ draft }: { draft?: Draft }) {
  const quiet = "inline-flex items-center gap-1 text-fg-muted";
  if (!draft) return <span className={quiet}><Check size={12} aria-hidden="true" /> All changes saved</span>;
  if (draft.state === "saving") return <span className={quiet}><Spinner size={12} label="" /> Saving…</span>;
  if (draft.state === "dirty") return <span className={quiet}>Unsaved changes</span>;
  if (draft.state === "conflict") return <span className="font-medium text-warning">Changed by someone else</span>;
  return <span className="font-medium text-danger">Not saved</span>;
}

const HELP: [string, [string[], string][]][] = [
  ["Move", [[["j"], "Next question"], [["k"], "Previous question"], [["/"], "Search"], [["Esc"], "Back to the list"]]],
  ["Answer", [[["Enter"], "Edit the answer"], [["1–9"], "Pick a response"], [["d"], "Draft with AI"], [["c"], "Copy the answer"]]],
  ["Decide", [[[MOD_KEY, "Enter"], "Approve and go to the next"], [["n"], "Not applicable"], [["t"], "Restricted"], [["u"], "Undo the last decision"], [["r"], "Reopen this question"]]],
  ["Several at once", [[["x"], "Select or unselect"], [["Shift", "A"], "Approve the selected"]]],
  ["Layout", [[["["], "Show or hide the question list"], [["]"], "Show or hide the side panel"], [["v"], "Versions and details"], [["?"], "This help"]]],
];

const TABS = { knowledge: "Library", past: "Past answers", details: "Details" } as const;
type Tab = keyof typeof TABS;

export function WorkspacePage({ session }: { session: SessionInfo }) {
  const { questionnaireId = "" } = useParams();
  // A different questionnaire starts clean: no selection, search or undo carried over.
  return <Workspace key={questionnaireId} questionnaireId={questionnaireId} session={session} />;
}

function Workspace({ questionnaireId, session }: { questionnaireId: string; session: SessionInfo }) {
  const [params, put] = useAddress();
  const qc = useQueryClient();
  const toast = useToast();
  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const choiceRef = useRef<HTMLDivElement>(null);
  const reopenRef = useRef<HTMLButtonElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [listOpen, setListOpen] = usePref<boolean>("workspace-list", true);
  const [panelOpen, setPanelOpen] = usePref<boolean>("workspace-panel", true);
  const [savedTab, setTab] = usePref<Tab>("workspace-tab", "knowledge");
  const [persistence, setPersistence] = useState<Persistence>("archive_only");
  const [target, setTarget] = useState<{ id: string | null; base: string | null }>({ id: null, base: null });
  const [dialog, setDialog] = useState<"help" | "export" | "add" | "edit" | null>(null);
  const [genScope, setGenScope] = useState<Run["scope"] | null>(null);
  const [marking, setMarking] = useState<Mark | null>(null);
  /** The last question resolved here, so a slip can be undone without hunting for it. */
  const [last, setLast] = useState<{ id: string; text: string; exhausted: boolean } | null>(null);

  const requested = params.get("filter") as Filter | null;
  const filter: Filter = FILTERS.some((f) => f.id === requested) ? requested! : "all";
  const section = params.get("section");
  const view = useMemo<View>(() => ({ filter, section, search }), [filter, section, search]);
  const key = viewKey(view);
  // Selection lives in state (updated synchronously) and is mirrored to the URL for reloads and links.
  // Router updates run as transitions, so reading it back from the URL lags behind fast keys.
  const [picked, setPicked] = useState<{ id: string | null; key: string }>(() => ({ id: params.get("q"), key: "" }));

  const qn = useQuery({ queryKey: ["questionnaire", questionnaireId], queryFn: () => api<Questionnaire>(`/api/questionnaires/${questionnaireId}`) });
  const questions = useQuery({ queryKey: ["questions", questionnaireId], queryFn: () => api<Question[]>(`/api/questionnaires/${questionnaireId}/questions`) });
  usePageTitle(qn.data?.title ?? "Questionnaire");
  const { drafts, draftOf, edit: editDraft, flush, discard, keepMine, unsaved, putQuestion, blocker } = useDrafts(questionnaireId);

  const editAllowed = can.editAnswers(session);
  const approveAllowed = can.approveAnswers(session);
  const manageAllowed = can.manageQuestionnaires(session);
  const gen = useGeneration(questionnaireId, can.readQuestionnaires(session));
  const roles = session.person?.roles ?? [];
  const knowledgeRead = knowledgeCan.read(roles);
  const keepAllowed = knowledgeCan.edit(roles);
  const tabs = { knowledge: knowledgeRead, past: can.readHistory(session), details: true } satisfies Record<Tab, boolean>;
  const tab: Tab = tabs[savedTab] ? savedTab : "details";
  const open = qn.data?.status === "open";

  const all = useMemo(() => questions.data ?? [], [questions.data]);
  const { visible, current } = useMemo(() => resolveView(all, view, picked), [all, view, picked]);
  const sections = useMemo(() => sectionProgress(all), [all]);
  const chosen = useMemo(() => visible.filter((x) => selected.has(x.id) && !isResolved(x)), [visible, selected]);
  const index = current ? visible.indexOf(current) : -1;
  // Key repeats must move from where the last key left off, even before React re-renders.
  const posRef = useRef<string | null>(picked.id);

  const select = useCallback(
    (id: string | undefined | null) => {
      if (!id) return;
      const prev = posRef.current;
      posRef.current = id;
      setPicked({ id, key });
      if (prev && prev !== id) void flush(prev).catch(() => null);
      put({ q: id });
    },
    [flush, put, key],
  );
  const setView = useCallback(
    (v: Partial<View>) => {
      if (v.search !== undefined) setSearch(v.search);
      if (v.filter === undefined && v.section === undefined) return;
      put({ ...(v.filter !== undefined && { filter: v.filter }), ...(v.section !== undefined && { section: v.section }) });
    },
    [put],
  );
  // The view changed (or loaded): what it shows is now the selection, and hidden questions are unticked.
  useEffect(() => {
    if (current && (current.id !== picked.id || picked.key !== key)) select(current.id);
  }, [current, picked, key, select]);
  useEffect(() => {
    setSelected((s) => {
      const keep = visible.filter((x) => s.has(x.id) && !isResolved(x));
      return keep.length === s.size ? s : new Set(keep.map((x) => x.id));
    });
  }, [visible]);
  const me = session.person?.id;
  const place = open ? current?.id : undefined;
  useEffect(() => {
    if (place && me) rememberPlace(me, { id: questionnaireId, question: place });
  }, [me, questionnaireId, place]);
  useEffect(() => {
    setPersistence("archive_only");
    setTarget({ id: null, base: null });
    bodyRef.current?.scrollTo?.(0, 0);
  }, [current?.id]);

  const edit = (x: Question, v: { choice?: string | null; text?: string }) => {
    setLast(null);
    editDraft(x, v);
  };
  /** A past answer as the beginning of this one: the person's own draft, unapproved and without a citation. */
  const startFrom = (x: Question, h: PastGroup) => {
    const before = draftOf(x.id)?.text ?? x.current?.text ?? "";
    // The yes or no goes where this question wants it, and stays in the text when it has no place for one:
    // "Partial" is half of what was said.
    const options = x.slots.includes("choice") ? (x.constraints.choice?.allowed_values ?? []) : [];
    const option = h.choice && options.find((o) => o.toLowerCase() === h.choice!.trim().toLowerCase());
    const said = (option && h.answer?.trim()) || pastText(h);
    const written = before.trim() ? `${before.trimEnd()}\n${said}` : said;
    const unpicked = !(draftOf(x.id)?.choice ?? x.current?.choice ?? "").trim();
    edit(x, { text: written, ...(option && unpicked ? { choice: option } : {}) });
    toast("Added to your draft. Check that it is still true.", "info", {
      label: "Undo",
      onClick: () => {
        // Saved by now, perhaps, and perhaps written on since: then it is the person's own text.
        const now = fresh(x);
        if (isResolved(now)) return toast("This question has been decided since, so nothing was taken out.", "info");
        if ((draftOf(x.id)?.text ?? now.current?.text ?? "") !== written) return toast("You have changed the answer since, so nothing was taken out.", "info");
        edit(now, { text: before, ...(option && unpicked ? { choice: null } : {}) });
      },
    });
  };
  const invalidate = () => {
    void qc.invalidateQueries({ queryKey: ["questionnaire", questionnaireId] });
    void qc.invalidateQueries({ queryKey: QUESTIONNAIRES_KEY });
  };
  const fresh = (x: Question) => qc.getQueryData<Question[]>(["questions", questionnaireId])?.find((y) => y.id === x.id) ?? x;
  const onFailure = (e: unknown, what: string) => {
    if (e instanceof ApiError && e.status === 409 && e.code === "stale") {
      const theirs = (e.details as { question?: Question } | undefined)?.question;
      if (theirs) putQuestion(theirs);
      toast(`${what}: the question changed meanwhile. Check the current answer and try again.`, "danger");
    } else toast(`${what}: ${e instanceof Error ? e.message : String(e)}`, "danger");
  };
  /** Saves the edit on screen first, so an action never applies to an older stored version (review M4). */
  const settled = async (x: Question, again: string): Promise<Question> => {
    if (draftOf(x.id)) {
      if (draftOf(x.id)!.state === "conflict") throw new ApiError(409, "conflict", "Resolve the conflict with the other edit first.");
      await flush(x.id);
      if (draftOf(x.id)) throw new ApiError(409, "unsaved", `The answer changed while saving. ${again} once it's saved.`);
    }
    return fresh(x);
  };
  /** A question was resolved: remember it for Undo and move to the next one that isn't. */
  const resolvedNow = (x: Question, text: string) => {
    putQuestion(x);
    invalidate();
    // The reply can come after someone has gone on by themselves: they stay where they are.
    if (posRef.current !== x.id) return setLast({ id: x.id, text, exhausted: false });
    const next = nextUnresolved(visible, x.id);
    setLast({ id: x.id, text, exhausted: !next });
    if (next) select(next.id);
  };

  const approve = useMutation({
    mutationFn: async (x: Question) => {
      const f = await settled(x, "Approve again");
      if (!f.current) throw new ApiError(422, "no_answer", "There's no answer to approve yet.");
      if (missingChoice(f, f.current.choice)) throw new ApiError(422, "choice_required", "Pick one of the allowed responses first.");
      const updating = persistence === "update_existing";
      if (updating && !target.id) throw new ApiError(422, "target_required", "Pick the statement to update, or choose another option.");
      return api<{ question: Question }>(`/api/questions/${x.id}/approve`, {
        method: "POST",
        body: { version_id: f.current.id, persistence, target_item_id: updating ? target.id : null, target_base_revision_id: updating ? target.base : null },
      });
    },
    onSuccess: (r) => {
      if (persistence !== "archive_only") toast(persistence === "update_existing" ? "Approved. The change to the statement is waiting for approval." : "Approved. A draft statement was created; it needs approval before reuse.");
      resolvedNow(r.question, "approved");
    },
    onError: (e) => onFailure(e, "Not approved"),
  });
  const insert = useMutation({
    mutationFn: async ({ x, revisionId }: { x: Question; revisionId: string }) => {
      const f = await settled(x, "Insert again");
      return knowledgeApi.insert(x.id, f.current?.id ?? null, [revisionId]) as Promise<{ question: Question }>;
    },
    onSuccess: (r) => {
      putQuestion(r.question);
      invalidate();
      toast("Inserted with a citation. Review the wording before approving.");
    },
    onError: (e) => onFailure(e, "Not inserted"),
  });
  const mark = useMutation({
    mutationFn: async ({ x, status }: { x: Question; status: Mark }) => {
      const f = await settled(x, "Try again");
      return api<{ question: Question }>(`/api/questions/${x.id}/status`, { method: "POST", body: { status, revision: f.revision } });
    },
    onSuccess: (r, { status }) => resolvedNow(r.question, `marked ${MARK[status]}`),
    onError: (e) => onFailure(e, "Not changed"),
  });
  const reopen = useMutation({
    mutationFn: (id: string) => {
      const x = qc.getQueryData<Question[]>(["questions", questionnaireId])?.find((y) => y.id === id);
      return api<{ question: Question }>(`/api/questions/${id}/reopen`, { method: "POST", body: { revision: x?.revision ?? 0 } });
    },
    onSuccess: (r) => {
      putQuestion(r.question);
      invalidate();
      setLast(null);
      select(r.question.id);
    },
    onError: (e) => onFailure(e, "Not reopened"),
  });
  const bulk = useMutation({
    mutationFn: async (items: Question[]) => {
      const ids = items.map((x) => x.id);
      await Promise.allSettled(ids.filter((id) => draftOf(id)).map((id) => flush(id)));
      // A question whose edit didn't save (conflict, error, still changing) is left out, never approved
      // at its older stored version (review M4).
      const left = items.filter((x) => draftOf(x.id));
      const ready = items.filter((x) => !draftOf(x.id)).map(fresh).filter(approvable);
      if (!ready.length) throw new ApiError(422, "nothing", left.length ? "The selected edits haven't saved yet; nothing was approved." : "None of the selected questions has an answer waiting for approval.");
      const r = await api<{ approved: Question[]; skipped: { display_id?: string; message?: string; code: string }[] }>(`/api/questionnaires/${questionnaireId}/approvals`, {
        method: "POST",
        body: { items: ready.map((x) => ({ question_id: x.id, version_id: x.current!.id })) },
      });
      return { done: r.approved, skipped: [...left.map((x) => ({ display_id: x.display_id, message: "edit not saved", code: "unsaved" })), ...r.skipped], verb: "approved" };
    },
    onSuccess: (r) => bulkDone(r),
    onError: (e) => onFailure(e, "Bulk approval failed"),
  });
  const bulkMark = useMutation({
    mutationFn: async ({ items, status }: { items: Question[]; status: Mark }) => {
      await Promise.allSettled(items.filter((x) => draftOf(x.id)).map((x) => flush(x.id)));
      const left = items.filter((x) => draftOf(x.id));
      const ready = items.filter((x) => !draftOf(x.id)).map(fresh);
      if (!ready.length) throw new ApiError(422, "nothing", "The selected edits haven't saved yet; nothing was changed.");
      const r = await api<{ changed: Question[]; skipped: { display_id?: string; message?: string; code: string }[] }>(`/api/questionnaires/${questionnaireId}/statuses`, {
        method: "POST",
        body: { status, items: ready.map((x) => ({ question_id: x.id, revision: x.revision })) },
      });
      return { done: r.changed, skipped: [...left.map((x) => ({ display_id: x.display_id, message: "edit not saved", code: "unsaved" })), ...r.skipped], verb: `marked ${MARK[status]}` };
    },
    onSuccess: (r) => {
      setMarking(null);
      bulkDone(r);
    },
    onError: (e) => {
      setMarking(null);
      onFailure(e, "Not changed");
    },
  });
  const bulkDone = (r: { done: Question[]; skipped: { display_id?: string; message?: string; code: string }[]; verb: string }) => {
    r.done.forEach(putQuestion);
    setSelected(new Set());
    setLast(null);
    invalidate();
    const why = r.skipped.slice(0, 3).map((s) => `${s.display_id ?? ""} ${(s.message ?? s.code).replace(/\.$/, "")}`);
    toast(`${r.done.length} ${r.verb}.${r.skipped.length ? ` ${r.skipped.length} skipped: ${why.join("; ")}` : ""}`, r.skipped.length ? "info" : "success");
    if (r.skipped.length) void qc.invalidateQueries({ queryKey: ["questions", questionnaireId] });
    const done = new Set(r.done.map((x) => x.id));
    if (current && done.has(current.id)) select(nextUnresolved(visible.filter((x) => x.id === current.id || !done.has(x.id)), current.id)?.id);
  };
  const qnAction = useMutation({
    mutationFn: (action: "complete" | "reopen") => api(`/api/questionnaires/${questionnaireId}/${action}`, { method: "POST" }),
    onSuccess: (_r, action) => {
      invalidate();
      toast(action === "complete" ? "Questionnaire marked complete." : "Questionnaire reopened.");
    },
    onError: (e) => toast(e.message, "danger"),
  });

  const copy = (x: Question) => {
    const d = drafts[x.id];
    const value = [d ? d.choice : x.current?.choice, d ? d.text : x.current?.text].filter(Boolean).join("\n\n");
    if (!value) return toast("Nothing to copy yet.", "info");
    void navigator.clipboard?.writeText(value).then(
      () => toast("Answer copied."),
      () => toast("Couldn't reach the clipboard.", "danger"),
    );
  };
  const toggle = (id: string, range = false) =>
    setSelected((s) => {
      const n = new Set(s);
      const from = visible.findIndex((x) => x.id === posRef.current);
      const to = visible.findIndex((x) => x.id === id);
      if (range && from >= 0 && to >= 0) visible.slice(Math.min(from, to), Math.max(from, to) + 1).forEach((x) => !isResolved(x) && n.add(x.id));
      else if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const showPanel = (t: Tab) => {
    setTab(t);
    setPanelOpen(true);
  };
  const draftWithAi = (x: Question) => {
    if (!gen.status.data?.can_generate || gen.active) return;
    if (gen.ready) gen.start.mutate({ scope: "one", ids: [x.id] });
    else setGenScope("one"); // the dialog says what is missing
  };
  /** Enter always lands somewhere useful: the text, else the responses, else what unlocks them. */
  const focusEditor = () => {
    const choice = choiceRef.current?.querySelector<HTMLElement>('[tabindex="0"]:not([disabled])');
    const field = textRef.current && !textRef.current.disabled ? textRef.current : null;
    (field ?? choice ?? reopenRef.current)?.focus();
  };

  // Keyboard map. Single keys act only when not typing; Ctrl/⌘+Enter and Esc work everywhere.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (document.querySelector('[role="dialog"],[role="menu"]')) return;
      const typing = isTyping(e.target);
      const x = current;
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        if (x && approveAllowed && open && !isResolved(x) && !approve.isPending && (approvable(x) || drafts[x.id])) {
          e.preventDefault();
          approve.mutate(x);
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
        e.preventDefault();
        const at = Math.max(0, visible.findIndex((y) => y.id === posRef.current));
        select(visible[Math.min(visible.length - 1, Math.max(0, at + d))]?.id);
      };
      const k = e.key;
      const inList = e.target === listRef.current;
      const canEdit = !!x && editAllowed && open && !isResolved(x);
      if (k === "j" || (k === "ArrowDown" && inList)) go(1);
      else if (k === "k" || (k === "ArrowUp" && inList)) go(-1);
      else if (k === "/") {
        e.preventDefault();
        setListOpen(true);
        requestAnimationFrame(() => searchRef.current?.focus());
      } else if (k === "?") {
        e.preventDefault();
        setDialog("help");
      } else if (k === "[") setListOpen(!listOpen);
      else if (k === "]") setPanelOpen(!panelOpen);
      else if (k === "u" && last && approveAllowed && open) reopen.mutate(last.id);
      else if (!x) return;
      else if (k === "Enter" && !takesEnter(e.target)) {
        e.preventDefault();
        focusEditor();
      } else if (k === "v") (panelOpen && tab === "details" ? setPanelOpen(false) : showPanel("details"));
      else if (k === "c") copy(x);
      else if (k === "x" && open && (approveAllowed || editAllowed) && !isResolved(x)) toggle(x.id);
      else if (k === "A" && e.shiftKey && approveAllowed && chosen.length && open) bulk.mutate(chosen);
      else if (k === "d" && canEdit) draftWithAi(x);
      else if (k === "n" && canEdit) mark.mutate({ x, status: "not_applicable" });
      else if (k === "t" && canEdit) mark.mutate({ x, status: "restricted" });
      else if (k === "r" && approveAllowed && open && isResolved(x)) reopen.mutate(x.id);
      else if (/^[1-9]$/.test(k) && canEdit) {
        const a = x.constraints.choice?.allowed_values?.[Number(k) - 1];
        if (a && x.slots.includes("choice")) edit(x, { choice: a });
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
  const choice = q ? (draft ? draft.choice : (q.current?.choice ?? null)) : null;
  const text = q ? (draft ? draft.text : (q.current?.text ?? "")) : "";
  const resolved = !!q && isResolved(q);
  const choiceMissing = !!q && missingChoice(q, choice);
  const answered = !!q && (approvable(q) || !!draft);
  const canApprove = answered && draft?.state !== "conflict" && !choiceMissing && !!q && validate(q, choice, text).length === 0;
  const canEdit = editAllowed && open && !resolved;
  const progress = qn.data.progress;
  const unresolved = all.filter((x) => !isResolved(x)).length;
  const unanswered = all.filter((x) => !isResolved(x) && !x.current).length;
  const following = q ? nextUnresolved(visible, q.id) : null;
  const here = sections.length > 1 && q ? sections.find((s) => s.name === (q.section ?? "")) : null;
  const lockReason = !open
    ? "This questionnaire is complete. Reopen it to make changes."
    : q?.status === "approved"
      ? "Approved. Reopen it to edit; the approval then no longer applies."
      : q?.status === "not_applicable"
        ? "Marked not applicable. Reopen it to answer."
        : q?.status === "restricted"
          ? "Marked restricted. Reopen it to answer."
          : null;
  const lastQ = last && all.find((x) => x.id === last.id);
  const allDone = open && all.length > 0 && unresolved === 0;
  const exportable = can.exportQuestionnaires(session) && qn.data.has_template;
  const panel = panelOpen && !!q;

  return (
    <div className="flex flex-col md:-m-8 md:h-[calc(100%+4rem)]">
      <header className="flex items-center gap-x-4 gap-y-3 border-border pb-4 max-md:flex-wrap md:border-b md:px-5 md:py-3">
        <div className="min-w-0 flex-1 max-md:basis-full">
          <div className="flex items-center gap-2">
            <Link to="/questionnaires" className="shrink-0 rounded-sm text-sm text-fg-muted hover:text-fg max-lg:sr-only">
              Questionnaires
            </Link>
            <span aria-hidden="true" className="text-fg-muted max-lg:hidden">
              /
            </span>
            <h1 className="min-w-0 truncate text-base font-semibold text-fg" title={qn.data.title}>
              {qn.data.title}
            </h1>
            {!open && <Badge tone="success">Completed</Badge>}
          </div>
          <div className="mt-1 flex items-center gap-x-3 overflow-hidden text-xs whitespace-nowrap text-fg-muted">
            <ProgressBar value={progress.resolved} total={progress.total} className="w-28 shrink-0" />
            <span className="tabular-nums" aria-live="polite">
              {progress.resolved} of {progress.total} resolved
            </span>
            {open && qn.data.due_at && <DueDate q={qn.data} />}
            <span className="truncate">{[qn.data.customer_name, qn.data.display_id].filter(Boolean).join(" · ")}</span>
            {unsaved && <span role="status">Unsaved changes…</span>}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <GenerationBar gen={gen} current={resolved ? null : q} selectedIds={chosen.map((x) => x.id)} unansweredCount={unanswered} open={open} dialog={genScope} onDialog={setGenScope} />
          {editAllowed && open && !qn.data.has_template && (
            <Button size="sm" icon={<ListPlus size={14} aria-hidden="true" />} onClick={() => setDialog("add")}>
              Add questions
            </Button>
          )}
          {manageAllowed && !open && (
            <Button size="sm" onClick={() => qnAction.mutate("reopen")} loading={qnAction.isPending}>
              Reopen
            </Button>
          )}
          {manageAllowed && allDone && (
            <Button size="sm" variant={exportable ? "secondary" : "primary"} icon={<CircleCheck size={14} aria-hidden="true" />} onClick={() => qnAction.mutate("complete")} loading={qnAction.isPending}>
              Mark complete
            </Button>
          )}
          {exportable && (
            <Button size="sm" variant="primary" icon={<FileOutput size={14} aria-hidden="true" />} onClick={() => setDialog("export")}>
              Export
            </Button>
          )}
          <Menu
            trigger={<IconButton label="More actions" icon={<MoreHorizontal size={16} aria-hidden="true" />} />}
            items={[
              manageAllowed && { label: "Edit details", icon: <Pencil size={14} />, onSelect: () => setDialog("edit") },
              editAllowed && open && qn.data.has_template && { label: "Add follow-up questions", icon: <ListPlus size={14} />, onSelect: () => setDialog("add") },
              exportable && { label: "Download the original", icon: <Download size={14} />, href: `/api/questionnaires/${questionnaireId}/original` },
              manageAllowed && open && !allDone && { label: "Mark complete", icon: <CircleCheck size={14} />, disabled: true, hint: `${unresolved} unresolved` },
              { label: listOpen ? "Hide the question list" : "Show the question list", icon: <PanelLeft size={14} />, hint: "[", separated: true, onSelect: () => setListOpen(!listOpen) },
              { label: panelOpen ? "Hide the side panel" : "Show the side panel", icon: <PanelRight size={14} />, hint: "]", onSelect: () => setPanelOpen(!panelOpen) },
              { label: "Keyboard shortcuts", icon: <Keyboard size={14} />, hint: "?", onSelect: () => setDialog("help") },
            ]}
          />
        </div>
      </header>

      {/* Columns follow the space this page has, not the window: the sidebar may be open or closed. Without
          room for three, the side panel sits under the editor, so the evidence stays in view. */}
      <div className="@container min-h-0 flex-1 max-md:rounded-lg max-md:border max-md:border-border">
        <div
          className={cn(
            "grid h-full min-h-0 bg-surface md:grid-rows-[minmax(0,1fr)]",
            listOpen && "md:grid-cols-[15rem_minmax(0,1fr)] @5xl:grid-cols-[16rem_minmax(0,1fr)] @6xl:grid-cols-[19rem_minmax(0,1fr)]",
            panel && "md:grid-rows-[minmax(0,1fr)_minmax(0,38%)] @5xl:grid-rows-[minmax(0,1fr)]",
            panel && (listOpen ? "@5xl:grid-cols-[16rem_minmax(0,1fr)_18rem] @6xl:grid-cols-[19rem_minmax(0,1fr)_21rem]" : "@3xl:grid-cols-[minmax(0,1fr)_21rem] @3xl:grid-rows-[minmax(0,1fr)]"),
          )}
        >
          {listOpen && (
            <div className={cn("flex min-h-0 flex-col [&>section]:flex-1", panel && "md:row-span-2 @5xl:row-span-1")}>
              <QuestionList
                all={all}
                visible={visible}
                current={q}
                view={view}
                onView={setView}
                sections={sections}
                selected={selected}
                chosen={chosen}
                onToggle={toggle}
                onSelectAll={(ids) => setSelected(new Set(ids))}
                onPick={select}
                drafts={drafts}
                gen={gen}
                open={open}
                approveAllowed={approveAllowed}
                editAllowed={editAllowed}
                bulkApprove={() => bulk.mutate(chosen)}
                bulkBusy={bulk.isPending}
                bulkMenu={[
                  editAllowed && { label: "Mark not applicable", icon: <MinusCircle size={14} />, onSelect: () => setMarking("not_applicable") },
                  editAllowed && { label: "Mark restricted", icon: <Lock size={14} />, onSelect: () => setMarking("restricted") },
                  !!gen.status.data?.can_generate && !gen.active && { label: "Draft with AI", icon: <Sparkles size={14} />, onSelect: () => setGenScope("selected") },
                ]}
                listRef={listRef}
                searchRef={searchRef}
              />
            </div>
          )}

          <section aria-label="Answer" className="@container flex min-h-0 min-w-0 flex-col">
            {!q ? (
              <div className="p-5">
                {all.length === 0 ? (
                  <EmptyState
                    title="Add the customer's questions"
                    description="Paste a list, or rows copied from a spreadsheet."
                    action={
                      editAllowed && open ? (
                        <Button variant="primary" icon={<ListPlus size={14} aria-hidden="true" />} onClick={() => setDialog("add")}>
                          Add questions
                        </Button>
                      ) : undefined
                    }
                  />
                ) : (
                  <EmptyState title="Nothing to show here" description="No question matches this filter and search." />
                )}
              </div>
            ) : (
              <>
                <div ref={bodyRef} className="min-h-0 flex-1 overflow-auto p-5 @2xl:px-8 @2xl:py-6">
                  <div key={q.id} className="mx-auto flex max-w-2xl flex-col gap-5">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
                      <span className="font-medium">{q.vendor_question_id || q.display_id}</span>
                      <Badge tone={STATUS[q.status].tone}>{STATUS[q.status].label}</Badge>
                      {q.is_follow_up && <Badge>Follow-up</Badge>}
                      {q.constraints.required && <Badge>Required</Badge>}
                      {q.section && (
                        <span className="min-w-0 truncate">
                          {q.section}
                          {here && ` · ${here.resolved} of ${here.total} done`}
                        </span>
                      )}
                      <span className="ml-auto" aria-live="polite">
                        <SaveStatus draft={draft} />
                      </span>
                      <span className="-my-1 -mr-1.5 flex">
                        <IconButton label="Previous question (k)" icon={<ChevronUp size={16} aria-hidden="true" />} disabled={index <= 0} onClick={() => select(visible[index - 1]?.id)} />
                        <IconButton label="Next question (j)" icon={<ChevronDown size={16} aria-hidden="true" />} disabled={index >= visible.length - 1} onClick={() => select(visible[index + 1]?.id)} />
                      </span>
                    </div>
                    <h2 className="-mt-1 text-base leading-relaxed font-semibold whitespace-pre-wrap text-fg">{q.text}</h2>
                    {q.guidance && <p className="rounded-md bg-surface-sunken p-3 text-sm whitespace-pre-wrap text-fg-muted">{q.guidance}</p>}
                    <AnswerEditor
                      q={q}
                      draft={draft}
                      editable={editAllowed}
                      locked={lockReason}
                      hasTemplate={qn.data.has_template}
                      onEdit={(v) => edit(q, v)}
                      onRetry={() => void flush(q.id).catch(() => null)}
                      onDiscard={() => discard(q.id)}
                      onKeepMine={() => void keepMine(q.id).catch(() => null)}
                      textRef={textRef}
                      choiceRef={choiceRef}
                    />
                    <AiResult
                      questionnaireId={questionnaireId}
                      q={q}
                      gen={gen}
                      canAct={!!gen.status.data?.can_generate && canEdit}
                      hasLocalDraft={!!draft}
                      closestInView={panel && tab === "knowledge"}
                      inserting={insert.isPending}
                      onInsert={(revisionId) => insert.mutate({ x: q, revisionId })}
                    />
                    {/* An AI draft already lists the statements it is based on. */}
                    {!(gen.byQuestion.get(q.id)?.category === "drafted" && q.current?.origin.startsWith("ai_")) && <Citations citations={q.citations ?? []} disposition={q.citations?.length ? q.disposition : null} />}
                    {approveAllowed && keepAllowed && open && !resolved && answered && (
                      <PersistenceChoice value={persistence} onChange={setPersistence} target={target.id} onTarget={(id, base) => setTarget({ id, base })} answerText={text} />
                    )}
                  </div>
                </div>

                {/* The decision stays on one line in the same place, however long the answer is. */}
                <div className="shrink-0 border-t border-border bg-surface px-5 py-3 @2xl:px-8 max-md:sticky max-md:bottom-0">
                  <div className="mx-auto max-w-2xl">
                    {lastQ && last && (
                      <p className="mb-2 flex items-center gap-2 text-xs text-fg-muted" role="status">
                        <span className="truncate">
                          {lastQ.vendor_question_id || lastQ.display_id} {last.text}.
                          {last.exhausted && (unresolved ? ` Nothing else to resolve in this view.` : " Every question is resolved.")}
                        </span>
                        {approveAllowed && open && (
                          <button type="button" className="inline-flex shrink-0 items-center gap-1 font-medium text-accent hover:underline" onClick={() => reopen.mutate(last.id)}>
                            <Undo2 size={12} aria-hidden="true" /> Undo
                          </button>
                        )}
                        {last.exhausted && unresolved > 0 && (
                          <button type="button" className="shrink-0 font-medium text-accent hover:underline" onClick={() => setView({ filter: "unresolved", section: null, search: "" })}>
                            Show {unresolved} unresolved
                          </button>
                        )}
                      </p>
                    )}
                    {choiceMissing && answered && !resolved && open && approveAllowed && (
                      <p id="choice-needed" className="mb-2 text-xs text-fg-muted">
                        Pick a response to approve.
                      </p>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      {approveAllowed && open && !resolved && (
                        <Button
                          variant="primary"
                          className="px-3"
                          icon={<Check size={14} aria-hidden="true" />}
                          onClick={(e) => {
                            approve.mutate(q);
                            backToList(e, listRef);
                          }}
                          loading={approve.isPending}
                          disabled={!canApprove}
                          aria-describedby={choiceMissing && answered ? "choice-needed" : undefined}
                        >
                          {q.current?.origin === "prefilled" && !draft ? "Approve the file's value" : following ? "Approve and next" : "Approve"}
                          <span className="@max-lg:hidden">
                            <KeyboardHint keys={[MOD_KEY, "Enter"]} />
                          </span>
                        </Button>
                      )}
                      {canEdit && (
                        <>
                          <Button className="px-3" title="Not applicable (n)" disabled={mark.isPending} onClick={(e) => (mark.mutate({ x: q, status: "not_applicable" }), backToList(e, listRef))}>
                            <span className="@max-xl:hidden">Not applicable</span>
                            <span className="@xl:hidden">N/A</span>
                          </Button>
                          <Button className="px-3" title="Restricted: must not be answered here (t)" disabled={mark.isPending} onClick={(e) => (mark.mutate({ x: q, status: "restricted" }), backToList(e, listRef))}>
                            Restricted
                          </Button>
                        </>
                      )}
                      {resolved && open && approveAllowed && (
                        <Button ref={reopenRef} icon={<RotateCcw size={14} aria-hidden="true" />} onClick={() => reopen.mutate(q.id)} loading={reopen.isPending}>
                          Reopen
                        </Button>
                      )}
                      {resolved && following && (
                        <Button variant="ghost" onClick={(e) => (select(following.id), backToList(e, listRef))}>
                          Next unresolved
                        </Button>
                      )}
                      <span className="ml-auto flex shrink-0 items-center">
                        {canEdit && gen.ready && !q.current && !draft && !gen.pending.has(q.id) && !gen.byQuestion.has(q.id) && (
                          <Button size="sm" variant="ghost" className="mr-1" icon={<Sparkles size={14} aria-hidden="true" />} loading={gen.start.isPending} onClick={() => draftWithAi(q)}>
                            Draft
                          </Button>
                        )}
                        {answered && <IconButton label="Copy the answer (c)" icon={<Copy size={14} aria-hidden="true" />} onClick={() => copy(q)} />}
                      </span>
                    </div>
                  </div>
                </div>
              </>
            )}
          </section>

          {panel && (
            <aside aria-label="Question details" className="flex min-h-0 min-w-0 flex-col border-t border-border @5xl:border-t-0 @5xl:border-l">
              <div role="group" aria-label="Panel" className="flex shrink-0 items-center gap-1 px-3 pt-3 pb-2">
                {(Object.keys(TABS) as Tab[])
                  .filter((x) => tabs[x])
                  .map((x) => (
                    <button
                      key={x}
                      type="button"
                      aria-pressed={tab === x}
                      onClick={() => setTab(x)}
                      className={cn("rounded-sm px-2 py-1 text-xs", tab === x ? "bg-accent-subtle font-medium text-accent" : "text-fg-muted hover:bg-surface-sunken hover:text-fg")}
                    >
                      {TABS[x]}
                    </button>
                  ))}
                <IconButton label="Hide the side panel (])" icon={<PanelRight size={14} aria-hidden="true" />} onClick={() => setPanelOpen(false)} className="ml-auto h-7 w-7" />
              </div>
              <div key={q.id} className="min-h-0 flex-1 overflow-auto px-4 pt-1 pb-5">
                {tab === "knowledge" ? (
                  <KnowledgePanel
                    questionnaireId={questionnaireId}
                    q={q}
                    customer={qn.data.customer_name}
                    canInsert={canEdit}
                    canAllow={canEdit && knowledgeCan.approve(roles)}
                    inserting={insert.isPending}
                    onInsert={(revisionId) => insert.mutate({ x: q, revisionId })}
                  />
                ) : tab === "past" ? (
                  <PastPanel q={q} canUse={canEdit && (q.slots.includes("text") || q.slots.length === 0)} onUse={(h) => startFrom(q, h)} />
                ) : (
                  <DetailsPanel q={q} qn={qn.data} showAccess={can.manageAi(session)} canRestore={canEdit} onRestore={(v) => edit(q, { choice: v.choice, text: v.text })} />
                )}
              </div>
            </aside>
          )}
        </div>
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
        <p className="text-sm text-fg-muted">
          Questions with the edit:{" "}
          {Object.entries(drafts)
            .filter(([, d]) => d.state === "error" || d.state === "conflict")
            .map(([id]) => all.find((x) => x.id === id)?.display_id ?? "")
            .join(", ")}
        </p>
      </Dialog>
      <Dialog
        open={marking !== null}
        onOpenChange={(o) => !o && setMarking(null)}
        title={marking ? `Mark ${chosen.length} ${chosen.length === 1 ? "question" : "questions"} ${MARK[marking]}?` : "Mark questions"}
        description="They leave the unresolved list. Any answer they have is kept, and each can be reopened."
        footer={
          <>
            <Button onClick={() => setMarking(null)}>Cancel</Button>
            <Button variant="primary" loading={bulkMark.isPending} onClick={() => marking && bulkMark.mutate({ items: chosen, status: marking })}>
              Mark {marking && MARK[marking]}
            </Button>
          </>
        }
      >
        {null}
      </Dialog>
      <Dialog open={dialog === "help"} onOpenChange={(o) => !o && setDialog(null)} title="Keyboard shortcuts" wide>
        <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
          {HELP.map(([title, keys]) => (
            <section key={title}>
              <h3 className="mb-2 text-xs font-medium text-fg-muted">{title}</h3>
              <dl className="grid grid-cols-[5.5rem_1fr] items-center gap-y-2 text-sm">
                {keys.map(([k, label]) => (
                  <div key={label} className="contents">
                    <dt>
                      <KeyboardHint keys={k} />
                    </dt>
                    <dd className="text-fg">{label}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </Dialog>
      {dialog === "export" && (
        <ExportDialog
          questionnaire={qn.data}
          session={session}
          open
          onOpenChange={(o) => !o && setDialog(null)}
          onGoTo={(id) => {
            setDialog(null);
            setView({ filter: "all", section: null, search: "" });
            select(id);
          }}
        />
      )}
      {dialog === "edit" && (
        <EditDetailsDialog
          questionnaire={qn.data}
          onClose={() => setDialog(null)}
          onSaved={() => {
            setDialog(null);
            invalidate();
          }}
        />
      )}
      <AddQuestionsDialog
        questionnaireId={questionnaireId}
        hasTemplate={qn.data.has_template}
        sections={sections.map((s) => s.name)}
        open={dialog === "add"}
        onOpenChange={(o) => setDialog(o ? "add" : null)}
        onAdded={(added) => {
          qc.setQueryData<Question[]>(["questions", questionnaireId], (xs) => [...(xs ?? []), ...added]);
          invalidate();
          toast(added.length === 1 ? "Question added." : `${added.length} questions added.`);
          setView({ filter: "all", section: null, search: "" });
          select(added[0]?.id);
        }}
      />
    </div>
  );
}
