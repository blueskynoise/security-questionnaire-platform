import { describe, expect, it } from "vitest";
import { beginWith, takeBack } from "./history";

const YES_NO = ["Yes", "No"];
const said = { choice: "Yes", answer: "Backups are encrypted." };
const empty = { text: "", choice: null };

describe("a past answer as the beginning of a draft", () => {
  it("puts the yes or no where the question wants it", () => {
    expect(beginWith(said, YES_NO, empty)).toEqual({ text: "Backups are encrypted.", choice: "Yes" });
    expect(beginWith({ choice: "yes ", answer: null }, YES_NO, empty)).toEqual({ text: "yes.", choice: "Yes" });
  });
  it("keeps it in the text when the question has no place for it", () => {
    expect(beginWith({ choice: "Partial", answer: "Only databases." }, YES_NO, empty)).toEqual({ text: "Partial. Only databases." });
    expect(beginWith(said, [], empty)).toEqual({ text: "Yes. Backups are encrypted." });
  });
  it("adds to what is there and leaves a choice already made", () => {
    expect(beginWith(said, YES_NO, { text: "See below. \n", choice: "No" })).toEqual({ text: "See below.\nBackups are encrypted." });
  });
});

describe("taking it out again", () => {
  const added = beginWith(said, YES_NO, empty);
  it("restores what was there", () => {
    expect(takeBack(added, empty, { text: added.text, choice: "Yes" })).toEqual({ text: "", choice: null });
    expect(takeBack({ text: "a\nb" }, { text: "a", choice: "No" }, { text: "a\nb", choice: "No" })).toEqual({ text: "a" });
  });
  it("leaves a choice that was changed since", () => {
    expect(takeBack(added, empty, { text: added.text, choice: "No" })).toEqual({ text: "" });
  });
  it("does nothing once the text was written on", () => {
    expect(takeBack(added, empty, { text: `${added.text} Checked.`, choice: "Yes" })).toBeNull();
  });
});
