import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { Question, SaveResult, ValidationIssue } from "../../lib/questionnaires";

/**
 * Unsaved answer edits, kept per question so moving around never loses work.
 *
 * Every edit autosaves after a short pause; switching question, approving or leaving the page saves
 * at once. A save carries the version it was based on: if someone else saved in between, the server
 * refuses (409 "stale") and the draft is kept beside their version for the person to choose.
 */
export type DraftState = "dirty" | "saving" | "error" | "conflict";

export interface Draft {
  choice: string | null;
  text: string;
  /** The answer version this draft edits; null for a question with no answer yet. */
  base: string | null;
  state: DraftState;
  error?: string;
  /** The other person's version, on conflict. */
  theirs?: Question;
  seq: number;
}

const AUTOSAVE_MS = 800;
const CONTROL_RE = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/;

/** The same immediate checks the server runs on save and export (V3, V12). */
export function validate(q: Question, choice: string | null, text: string): ValidationIssue[] {
  const out: ValidationIssue[] = [];
  const c = q.constraints.choice;
  if (choice && c?.allowed_values?.length) {
    const ok =
      c.match === "case_insensitive"
        ? c.allowed_values.some((a) => a.trim().toLowerCase() === choice.trim().toLowerCase())
        : c.allowed_values.includes(choice);
    if (!ok) out.push({ check: "V3", slot: "choice", message: "Choice is not one of the allowed values" });
  }
  if (choice && c?.max_length && choice.length > c.max_length) out.push({ check: "V3", slot: "choice", message: `Longer than ${c.max_length} characters` });
  const tmax = q.constraints.text?.max_length;
  if (tmax && text.length > tmax) out.push({ check: "V3", slot: "text", message: `Longer than ${tmax} characters (${text.length})` });
  if (CONTROL_RE.test(choice ?? "")) out.push({ check: "V12", slot: "choice", message: "Contains control characters" });
  if (CONTROL_RE.test(text)) out.push({ check: "V12", slot: "text", message: "Contains control characters" });
  return out;
}

/** Mirrors the server's choice_required rule: a closed list of responses needs one picked to approve. */
export function missingChoice(q: Question, choice: string | null): boolean {
  return q.slots.includes("choice") && !!q.constraints.choice?.allowed_values?.length && !(choice ?? "").trim();
}

export function useDrafts(questionnaireId: string) {
  const qc = useQueryClient();
  const key = ["questions", questionnaireId];
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const ref = useRef(drafts);
  const timers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const inflight = useRef<Record<string, Promise<Question | null>>>({});
  const seq = useRef(0);

  const commit = useCallback((next: Record<string, Draft>) => {
    ref.current = next;
    setDrafts(next);
  }, []);
  const patch = useCallback(
    (id: string, d: Partial<Draft> | null) => {
      const next = { ...ref.current };
      if (d === null) delete next[id];
      else next[id] = { ...next[id]!, ...d };
      commit(next);
    },
    [commit],
  );
  const putQuestion = useCallback(
    (q: Question) => qc.setQueryData<Question[]>(key, (xs) => xs?.map((x) => (x.id === q.id ? q : x))),
    [qc, questionnaireId],
  );

  const save = useCallback(
    async (id: string): Promise<Question | null> => {
      clearTimeout(timers.current[id]);
      const pending = inflight.current[id];
      if (pending) {
        await pending.catch(() => null);
        if (!ref.current[id] || ref.current[id]!.state !== "dirty") return pending;
      }
      const d = ref.current[id];
      if (!d || d.state === "conflict") return null;
      const sent = d.seq;
      patch(id, { state: "saving", error: undefined });
      const run = (async () => {
        try {
          const r = await api<SaveResult>(`/api/questions/${id}/answer`, {
            method: "PUT",
            body: { base_version_id: d.base, choice: d.choice, text: d.text },
          });
          putQuestion(r.question);
          const now = ref.current[id];
          if (now && now.seq === sent) patch(id, null);
          else if (now) {
            patch(id, { base: r.question.current?.id ?? null, state: "dirty" });
            timers.current[id] = setTimeout(() => void save(id), AUTOSAVE_MS);
          }
          return r.question;
        } catch (e) {
          if (e instanceof ApiError && e.status === 409 && e.code === "stale") {
            const theirs = (e.details as { question?: Question } | undefined)?.question;
            if (theirs) putQuestion(theirs);
            patch(id, { state: "conflict", theirs, error: e.message });
          } else {
            patch(id, { state: "error", error: e instanceof Error ? e.message : String(e) });
          }
          throw e;
        } finally {
          delete inflight.current[id];
        }
      })();
      inflight.current[id] = run;
      return run;
    },
    [patch, putQuestion],
  );

  const edit = useCallback(
    (q: Question, values: { choice?: string | null; text?: string }) => {
      const prev = ref.current[q.id];
      const choice = values.choice !== undefined ? values.choice : (prev?.choice ?? q.current?.choice ?? null);
      const text = values.text !== undefined ? values.text : (prev?.text ?? q.current?.text ?? "");
      seq.current += 1;
      const next: Draft = {
        choice,
        text,
        base: prev?.base !== undefined ? prev.base : (q.current?.id ?? null),
        state: prev?.state === "conflict" ? "conflict" : prev?.state === "saving" ? "saving" : "dirty",
        theirs: prev?.theirs,
        error: prev?.state === "conflict" ? prev.error : undefined,
        seq: seq.current,
      };
      commit({ ...ref.current, [q.id]: next });
      clearTimeout(timers.current[q.id]);
      if (next.state !== "conflict") timers.current[q.id] = setTimeout(() => void save(q.id).catch(() => null), AUTOSAVE_MS);
    },
    [commit, save],
  );

  /** Saves now; resolves to the saved question (or null when there was nothing to save). */
  const flush = useCallback(async (id: string) => (ref.current[id] ? save(id) : null), [save]);
  const flushAll = useCallback(() => Promise.allSettled(Object.keys(ref.current).map((id) => save(id))), [save]);

  const discard = useCallback(
    (id: string) => {
      clearTimeout(timers.current[id]);
      patch(id, null);
    },
    [patch],
  );
  /** On conflict: keep my text on top of their version (a new version whose parent is theirs). */
  const keepMine = useCallback(
    (id: string) => {
      const d = ref.current[id];
      if (!d) return Promise.resolve(null);
      patch(id, { state: "dirty", base: d.theirs?.current?.id ?? null, theirs: undefined, error: undefined });
      return save(id);
    },
    [patch, save],
  );

  const unsaved = Object.values(drafts).length > 0;
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);
  // An edit that failed to save or conflicts can't be sent on the way out, so an in-app link asks
  // first (review L5). The router has no navigation blocking; a capturing listener runs before Link's.
  const stuck = Object.values(drafts).some((d) => d.state === "error" || d.state === "conflict");
  useEffect(() => {
    if (!stuck) return;
    const onClick = (e: MouseEvent) => {
      const a = e.target instanceof Element ? e.target.closest<HTMLAnchorElement>("a[href]") : null;
      if (!a || a.target || a.hasAttribute("download") || a.origin !== window.location.origin) return;
      if (a.pathname === window.location.pathname) return;
      if (!window.confirm("An edit on this page couldn't be saved. Leave anyway and lose it?")) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [stuck]);
  // Leaving the workspace inside the app: send what's pending (the request outlives the page). A draft
  // whose last save failed is tried once more.
  useEffect(
    () => () => {
      for (const id of Object.keys(ref.current)) {
        const st = ref.current[id]!.state;
        if (st === "dirty" || st === "error") void save(id).catch(() => null);
      }
    },
    [save],
  );

  /** The live draft (not the last render's): what approval must check after awaiting a save. */
  const draftOf = useCallback((id: string): Draft | undefined => ref.current[id], []);

  return { drafts, draftOf, edit, flush, flushAll, discard, keepMine, unsaved, putQuestion };
}
