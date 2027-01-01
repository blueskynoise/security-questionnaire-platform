import { describe, expect, it } from "vitest";
import { dueIn, plural } from "./format";

describe("plural", () => {
  it("counts", () => {
    expect(plural(1, "row")).toBe("1 row");
    expect(plural(1200, "row")).toBe("1,200 rows");
    expect(plural(2, "entry", "entries")).toBe("2 entries");
  });
});

describe("dueIn", () => {
  const now = new Date("2030-03-10T12:00:00Z");
  const at = (d: number) => new Date(now.getTime() + d * 86_400_000).toISOString();
  it("says how urgent it is", () => {
    expect(dueIn(at(-1), now)).toEqual({ text: "1 day overdue", tone: "danger" });
    expect(dueIn(at(3), now)).toEqual({ text: "Due in 3 days", tone: "warning" });
    expect(dueIn(at(12), now)).toEqual({ text: "Due in 12 days", tone: "neutral" });
  });
});
