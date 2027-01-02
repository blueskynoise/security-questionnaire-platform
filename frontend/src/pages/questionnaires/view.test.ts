import { describe, expect, it } from "vitest";
import type { Question } from "../../lib/questionnaires";
import { nextUnresolved, resolveView, sectionProgress, viewKey, type View } from "./view";

const make = (id: string, status: Question["status"], answered: boolean, section: string | null = null) =>
  ({ id, display_id: id, status, section, text: `Question ${id}`, vendor_question_id: null, current: answered ? { text: `answer ${id}`, origin: "manual" } : null }) as unknown as Question;
const all = [make("a", "open", false, "One"), make("b", "drafted", true, "One"), make("c", "approved", true, "Two"), make("d", "open", false, "Two")];
const view = (v: Partial<View>): View => ({ filter: "all", section: null, search: "", ...v });

describe("resolveView", () => {
  it("never keeps a question the new filter does not match", () => {
    const before = view({});
    for (const [filter, first] of [["drafted", "b"], ["approved", "c"]] as const) {
      const r = resolveView(all, view({ filter }), { id: "a", key: viewKey(before) });
      expect(r.current?.id).toBe(first);
      expect(r.visible.map((q) => q.id)).toEqual([first]);
    }
    expect(resolveView(all, view({ filter: "open" }), { id: "b", key: viewKey(before) }).current?.id).toBe("a");
  });
  it("keeps the current question when it matches the new filter", () => {
    expect(resolveView(all, view({ filter: "unresolved" }), { id: "d", key: viewKey(view({})) }).current?.id).toBe("d");
  });
  it("keeps a question listed after it is resolved, while the view stays the same", () => {
    const v = view({ filter: "unresolved" });
    const r = resolveView(all, v, { id: "c", key: viewKey(v) });
    expect(r.current?.id).toBe("c");
    expect(r.visible.map((q) => q.id)).toEqual(["a", "b", "c", "d"]);
  });
  it("shows nothing rather than an unrelated question when nothing matches", () => {
    expect(resolveView(all, view({ search: "zzz" }), { id: "a", key: viewKey(view({})) })).toEqual({ visible: [], current: null });
  });
  it("narrows to a section", () => {
    expect(resolveView(all, view({ section: "Two" }), { id: "a", key: "" }).visible.map((q) => q.id)).toEqual(["c", "d"]);
  });
});

describe("nextUnresolved", () => {
  it("looks below first, then wraps to the top, and never returns the same question", () => {
    expect(nextUnresolved(all, "b")?.id).toBe("d");
    expect(nextUnresolved(all, "d")?.id).toBe("a");
    expect(nextUnresolved([all[0]!, all[2]!], "a")).toBeNull();
  });
});

it("counts progress by section", () => {
  expect(sectionProgress(all)).toEqual([
    { name: "One", total: 2, resolved: 0 },
    { name: "Two", total: 2, resolved: 1 },
  ]);
});
