import { describe, expect, it } from "vitest";
import type { SessionInfo } from "../lib/api";
import type { Batch, LibraryState } from "../lib/history";
import type { Summary } from "../lib/knowledge";
import type { Questionnaire } from "../lib/questionnaires";
import { needsOf, resumeAt } from "./Overview";

const person = (roles: string[], curation = true) => ({ person: { id: "me", roles, curation_access: curation } }) as unknown as SessionInfo;
const admin = person(["admin"]);
const qn = (id: string, total: number, resolved: number, drafted = 0): Questionnaire =>
  ({ id, title: `Review ${id}`, status: "open", progress: { total, resolved, by_status: drafted ? { drafted } : {} } }) as unknown as Questionnaire;
const batch = (id: string, attention: number) => ({ id, label: `Import ${id}`, attention }) as unknown as Batch;
const library = (x: Partial<LibraryState>): LibraryState =>
  ({ answers: 0, behind: false, active: null, last: null, failed: null, decisions: { open: 0, by_category: {} }, ...x }) as unknown as LibraryState;
const summary = (x: Partial<Summary>): Summary =>
  ({ by_status: { draft: 0, approved: 0, suspended: 0, archived: 0, rejected: 0 }, approved_stale: 0, pending_revisions: 0, flagged: 0, contradicting: 0, ...x }) as unknown as Summary;
const keys = (s: SessionInfo, x: Parameters<typeof needsOf>[1]) => needsOf(s, x).map((n) => n.key);

describe("what needs a person", () => {
  it("names nothing when nothing waits", () => {
    expect(needsOf(admin, { open: [qn("a", 3, 1)], batches: [batch("b", 0)], library: library({ answers: 5, last: {} as never }), summary: summary({}) })).toEqual([]);
  });

  it("sees work that exists without a live questionnaire", () => {
    expect(keys(admin, { open: [], batches: [batch("b", 1)], library: library({ answers: 3762 }) })).toEqual(["import", "library"]);
  });

  it("puts what holds other work up first, and links to exactly that work", () => {
    const all = needsOf(admin, {
      open: [qn("a", 5, 0), qn("b", 5, 1, 2), qn("c", 5, 1, 1)],
      batches: [batch("x", 2)],
      library: library({ answers: 10, last: {} as never, decisions: { open: 4, by_category: { conflict: 3, ready: 1 } } as never }),
      summary: summary({ flagged: 1, contradicting: 2, pending_revisions: 1, approved_stale: 2 }),
    });
    expect(all.map((n) => [n.key, n.to])).toEqual([
      ["import", "/imports/x"],
      ["answers", "/questionnaires/b?filter=drafted"],
      ["flagged", "/library?show=flagged"],
      ["contradicting", "/library?show=contradicting"],
      ["statements", "/library?show=waiting"],
      ["decisions", "/review"],
      ["overdue", "/library?show=overdue"],
    ]);
    expect(all.find((n) => n.key === "answers")!.title).toBe("3 drafted answers to approve");
  });

  it("leads to where the library is updated, and says why", () => {
    const at = (x: Partial<LibraryState>) => needsOf(admin, { open: [], library: library({ answers: 10, ...x }) }).map((n) => [n.title, n.to]);
    expect(at({})).toEqual([["10 past answers can become your answer library", "/review"]]);
    expect(at({ last: {} as never, behind: true })).toEqual([["New past answers are not in the library yet", "/past-answers/analysis"]]);
    expect(at({ last: {} as never, behind: true, older: true })).toEqual([["Your past answers can take fewer decisions", "/past-answers/analysis"]]);
  });

  it("says when a questionnaire only has to be sent", () => {
    expect(needsOf(admin, { open: [qn("a", 3, 3), qn("b", 0, 0)] }).map((n) => [n.key, n.to])).toEqual([["export", "/questionnaires/a"]]);
  });

  it("asks nobody for what they may not do", () => {
    const x = { open: [qn("b", 5, 1, 2)], batches: [batch("x", 2)], library: library({ answers: 10, decisions: { open: 4, by_category: {} } as never }), summary: summary({ flagged: 1 }) };
    expect(keys(person(["viewer"]), x)).toEqual([]);
    expect(keys(person(["approver"]), x)).toEqual(["answers", "flagged", "decisions"]);
  });

  it("offers no decisions while they are being put together", () => {
    const x = library({ answers: 10, last: {} as never, active: {} as never, decisions: { open: 4, by_category: {} } as never });
    expect(keys(admin, { open: [], library: x })).toEqual([]);
  });
});

describe("where to go on", () => {
  const open = [qn("late", 4, 0), qn("mine", 9, 3)];
  it("is the question this person last worked on", () => {
    expect(resumeAt(open, [{ id: "gone" }, { id: "mine", question: "q7" }])).toMatchObject({ to: "/questionnaires/mine?q=q7", again: true });
  });
  it("is the most urgent one otherwise, and never a finished one", () => {
    expect(resumeAt([qn("done", 2, 2), ...open], [{ id: "done" }])).toMatchObject({ to: "/questionnaires/late?filter=unresolved", again: false });
    expect(resumeAt([qn("done", 2, 2)], [{ id: "done" }])).toBeNull();
  });
});
