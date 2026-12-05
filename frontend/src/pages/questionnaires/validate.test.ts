import { describe, expect, it } from "vitest";
import type { Question } from "../../lib/questionnaires";
import { validate } from "./useDrafts";

const q = (constraints: Question["constraints"]): Question =>
  ({ id: "q", display_id: "Q-1", ordinal: 1, section: null, text: "?", guidance: null, vendor_question_id: null, constraints, slots: ["choice", "text"], status: "open", revision: 0, current: null, approved_version_id: null }) as Question;

describe("validate mirrors the server's immediate checks (V3, V12)", () => {
  const choice = { allowed_values: ["Yes", "No"], source: "mapping", match: "exact", max_length: null };
  it("accepts allowed values and free text", () => {
    expect(validate(q({ choice }), "Yes", "Fine.")).toEqual([]);
  });
  it("rejects a value outside the allowed list, respecting case rules", () => {
    expect(validate(q({ choice }), "yes", "")[0]?.check).toBe("V3");
    expect(validate(q({ choice: { ...choice, match: "case_insensitive" } }), " yes ", "")).toEqual([]);
  });
  it("enforces maximum length", () => {
    expect(validate(q({ text: { max_length: 5 } }), null, "123456")[0]).toMatchObject({ check: "V3", slot: "text" });
  });
  it("flags control characters but allows tabs and newlines", () => {
    expect(validate(q({}), null, "a\tb\nc\r\n")).toEqual([]);
    expect(validate(q({}), null, "bell\u0007")[0]?.check).toBe("V12");
  });
});
