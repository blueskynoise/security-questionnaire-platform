import { describe, expect, it } from "vitest";
import { parseQuestions } from "./pasteQuestions";

const q = (text: string, vendor_question_id: string | null = null, section: string | null = null) => ({ text, section, vendor_question_id });

describe("parseQuestions", () => {
  it("reads one question per line", () => {
    expect(parseQuestions("Do you encrypt data at rest?\n\nIs MFA enforced?\n")).toEqual([q("Do you encrypt data at rest?"), q("Is MFA enforced?")]);
  });
  it("keeps a single question whole, including a leading number it uses as the reference", () => {
    expect(parseQuestions("How long are backups kept?")).toEqual([q("How long are backups kept?")]);
    expect(parseQuestions("A vendor must notify us. Do you?")).toEqual([q("A vendor must notify us. Do you?")]);
    expect(parseQuestions("4.2 How long are backups kept?")).toEqual([q("How long are backups kept?", "4.2")]);
  });
  it("reads a numbered list with headings and wrapped lines", () => {
    const text = "Access control\n1.1 Is MFA enforced for\nprivileged users?\n1.2) Do you review access?\n\nBackups:\n2.1 How long are backups kept?";
    expect(parseQuestions(text)).toEqual([
      q("Is MFA enforced for privileged users?", "1.1", "Access control"),
      q("Do you review access?", "1.2", "Access control"),
      q("How long are backups kept?", "2.1", "Backups"),
    ]);
  });
  it("reads bullets without inventing references", () => {
    expect(parseQuestions("- Do you have a SOC 2 report?\n• Is it current?")).toEqual([q("Do you have a SOC 2 report?"), q("Is it current?")]);
  });
  it("does not read a question that starts with a word as numbered", () => {
    expect(parseQuestions("Is data encrypted?\nAre keys rotated?\nA backup exists?")).toEqual([q("Is data encrypted?"), q("Are keys rotated?"), q("A backup exists?")]);
  });
  it("reads rows copied from a spreadsheet, with a header, references, sections and quoted line breaks", () => {
    const text = 'ID\tSection\tQuestion\nAC-01\tAccess\t"Is MFA enforced?\nFor whom?"\nAC-02\tAccess\tDo you review access ""quarterly""?\nBK-01\tBackups\tHow long are backups kept?';
    expect(parseQuestions(text)).toEqual([
      q("Is MFA enforced? For whom?", "AC-01", "Access"),
      q('Do you review access ""quarterly""?', "AC-02", "Access"),
      q("How long are backups kept?", "BK-01", "Backups"),
    ]);
  });
  it("returns nothing for blank text", () => {
    expect(parseQuestions("  \n\t\n")).toEqual([]);
  });
});
