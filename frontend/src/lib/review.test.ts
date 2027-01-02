import { describe, expect, it } from "vitest";
import { clash, differences, missing, planOf, questionFor, settleBody, startDraft, type Statement, type TopicDetail } from "./review";

const statement = (id: string, text: string, more: Partial<Statement> = {}): Statement => ({
  id,
  display_id: id,
  revision: 1,
  status: "open",
  route: "recurrence",
  hidden: false,
  flags: [],
  questionnaires: 3,
  sources: 4,
  item: null,
  text,
  scope: null,
  scope_ids: [],
  disclosure: "external",
  ...more,
});

const topic = (relation: TopicDetail["relation"], ...statements: Statement[]): TopicDetail => ({
  id: "t",
  display_id: "T-1",
  question: "How long are backups kept?",
  area: "backup",
  category: "conflict",
  relation,
  status: "open",
  origin: "ai",
  revision: 7,
  questionnaires: 3,
  sources: 4,
  newest: null,
  note: null,
  asked: null,
  asked_id: null,
  decided_by: null,
  decided_at: null,
  decide: "35 or 90 days?",
  statements,
  earlier: [],
  library: [],
  outcome: {},
  policy: { separate_approvers: false, separate_for: [] },
  closed: false,
  can: { decide: true, add: true, approve: true, manage_scopes: true },
});

const A = statement("a", "Backups are kept for 35 days.");
const B = statement("b", "Backups are kept for 90 days.");

describe("where a decision starts", () => {
  it("picks a lone statement but confirms nothing", () => {
    const d = startDraft(topic("single", A));
    expect(d.choices.a).toMatchObject({ use: true, accurate: false, shareable: false });
  });
  it("leaves open where an answer about one product applies", () => {
    expect(startDraft(topic("single", A)).choices.a!.body.applicability).toBe("general");
    const asked = startDraft(topic("single", statement("a", "Yes, it is encrypted.", { asked_about: ["Falcon"] })));
    expect(asked.choices.a!.body).toMatchObject({ applicability: "unknown", scope_ids: [] });
  });
  it("picks nothing when different things answered one question", () => {
    expect(Object.values(startDraft(topic("question", A, B)).choices).map((c) => c.use)).toEqual([false, false]);
  });
  it("picks nothing when past answers disagree, however often one was said", () => {
    const d = startDraft(topic("conflict", statement("a", "35 days.", { questionnaires: 40 }), B));
    expect(Object.values(d.choices).map((c) => c.use)).toEqual([false, false]);
  });
  it("leaves a limit it cannot name open instead of assuming everything", () => {
    const d = startDraft(topic("single", statement("a", "x", { scope: "Atlas" })));
    expect(d.choices.a!.body.applicability).toBe("unknown");
    const known = startDraft(topic("single", statement("a", "x", { scope: "Atlas", scope_ids: ["s1"] })));
    expect(known.choices.a!.body).toMatchObject({ applicability: "scoped", scope_ids: ["s1"] });
  });
  it("never suggests sharing what is marked restricted", () => {
    const d = startDraft(topic("single", statement("a", "x", { flags: ["customer_commitment"], disclosure: "external" })));
    expect(d.choices.a!.body.disclosure).toBe("restricted");
  });
  it("leaves out statements that were already decided", () => {
    expect(Object.keys(startDraft(topic("conflict", A, { ...B, status: "history_only" })).choices)).toEqual(["a"]);
  });
});

describe("what deciding would do", () => {
  const both = () => {
    const t = topic("conflict", A, B);
    const d = startDraft(t);
    for (const c of Object.values(d.choices)) c.use = true;
    return { t, d };
  };
  it("stops two statements that disagree about the same thing", () => {
    const { t, d } = both();
    expect(clash(t, d)).toEqual(["a", "b"]);
    expect(planOf(t, d).blocked).toMatch(/same thing/);
    expect(planOf(t, { ...d, bothHold: true }).blocked).toBeNull();
  });
  it("accepts them for different products", () => {
    const { t, d } = both();
    Object.assign(d.choices.a!.body, { applicability: "scoped", scope_ids: ["s1"] });
    Object.assign(d.choices.b!.body, { applicability: "scoped", scope_ids: ["s2"] });
    expect(clash(t, d)).toEqual([]);
  });
  it("says plainly when nothing will be usable yet", () => {
    const t = topic("single", A);
    const d = startDraft(t);
    expect(planOf(t, d)).toMatchObject({ label: "Save", ready: 0 });
    expect(planOf(t, d).summary).toMatch(/until confirmed as accurate/);
    Object.assign(d.choices.a!, { accurate: true, shareable: true });
    expect(planOf(t, d)).toMatchObject({ label: "Add to library", ready: 1, summary: "Goes into the library, ready for answers." });
  });
  it("asks for an audience and a limit before sharing", () => {
    const d = startDraft(topic("single", statement("a", "x", { disclosure: null })));
    const c = d.choices.a!;
    expect(missing(c)).toBeNull();
    c.shareable = true;
    expect(missing(c)).toBe("Say who may see it.");
  });
  it("sends one choice for every open statement", () => {
    const t = topic("conflict", A, B);
    const d = startDraft(t);
    d.choices.a!.use = true;
    d.choices.b!.fate = "replaced";
    const body = settleBody(t, d);
    expect(body.revision).toBe(7);
    expect(body.choices.map((c) => [c.id, c.action, c.replaced])).toEqual([["a", "use", undefined], ["b", "history", true]]);
  });
});

describe("showing what differs", () => {
  const marked = (text: string, ...others: string[]) => differences(text, others).filter((p) => p.mark).map((p) => p.text);
  it("marks the value", () => {
    expect(marked("Backups are kept for 35 days.", "Backups are kept for 90 days.")).toEqual(["35"]);
    expect(marked("Backups are kept for three months.", "Backups are kept for 90 days.")).toEqual(["three months"]);
  });
  it("marks only the value when little else is shared", () => {
    expect(marked("Our backup retention period is three months.", "We keep database copies for 35 days.")).toEqual(["three months"]);
  });
  it("does not mark another word for the same thing", () => {
    expect(marked("Backups are retained for 90 days.", "We keep backups for 35 days.")).toEqual(["90"]);
  });
  it("marks the product and ignores inflection", () => {
    expect(marked("Atlas encrypts backups.", "Backups are encrypted.")).toEqual(["Atlas"]);
  });
  it("keeps the sentence intact", () => {
    const text = "We've kept logs for 12 months, 3 of them online.";
    expect(differences(text, ["Logs are kept for 1 year."]).map((p) => p.text).join("")).toBe(text);
  });
  it("marks nothing in a lone statement", () => {
    expect(marked("Anything at all.")).toEqual([]);
  });
});

it("writes a question someone else can answer without opening the app", () => {
  const q = questionFor(topic("conflict", A, B));
  expect(q).toContain("35 or 90 days?");
  expect(q).toContain("- Backups are kept for 90 days. (said in 3 questionnaires)");
});
