// Turns pasted text into questions: one per line, a numbered list, or rows copied from a spreadsheet.
// The person sees the result before anything is added, and fixes the text if it was read wrongly.

export interface PastedQuestion {
  text: string;
  section: string | null;
  vendor_question_id: string | null;
}

// "1.", "1)", "1.2.3", "Q12", "AC-01:", "(a)": a reference, then the question.
const NUMBERED = /^\(?(?![a-z]\s)((?:[A-Za-z]{1,6}[-_.]?)?\d+(?:[.\-_]\d+)*[a-z]?|[a-z])(?:[.):]+\s*|\s+[-–—]\s+|\s+)(?=\S)/;
const DOTTED = /^\(?((?:[A-Za-z]{1,6}[-_.]?)?\d+(?:[.\-_]\d+)*[a-z]?)[.):]*\s+(?=\S)/;
const BULLET = /^[-*•–—▪◦]\s+/;
const ID = /^(?:[A-Za-z]{1,8}[-_. ]?)?\d+(?:[.\-_]\d+)*[a-z]?[.)]?$/;
const HEADER = /^(?:#|no\.?|id|ref\.?|reference|question(?: ?(?:id|text|number))?|section|category|domain)$/i;

const clean = (s: string) => s.replace(/^"([\s\S]*)"$/, "$1").replace(/""/g, '"').replace(/[ \t\u00a0]+/g, " ").trim();

function heading(line: string): string | null {
  const md = /^#{1,6}\s+(.+)$/.exec(line);
  if (md) return md[1]!.trim();
  if (/:$/.test(line) && !/[?]/.test(line) && line.length <= 80) return line.replace(/:$/, "").trim();
  return null;
}

/** Splits spreadsheet rows, honouring quoted cells that hold line breaks. */
function rows(text: string): string[][] {
  const out: string[][] = [[""]];
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i]!;
    const row = out[out.length - 1]!;
    if (c === '"' && (quoted || row[row.length - 1] === "")) {
      if (quoted && text[i + 1] === '"') {
        row[row.length - 1] += '"';
        i++;
      } else quoted = !quoted;
    } else if (c === "\t" && !quoted) row.push("");
    else if (c === "\n" && !quoted) out.push([""]);
    else row[row.length - 1] += c;
  }
  return out.map((r) => r.map((c) => c.replace(/\s+/g, " ").trim())).filter((r) => r.some(Boolean));
}

function fromTable(text: string): PastedQuestion[] {
  const table = rows(text);
  const width = Math.max(...table.map((r) => r.length));
  const first = table[0]!;
  const body = first.filter(Boolean).every((c) => HEADER.test(c)) && table.length > 1 ? table.slice(1) : table;
  const column = (i: number) => body.map((r) => r[i] ?? "");
  const average = (i: number) => column(i).reduce((n, c) => n + c.length, 0) / body.length;
  const columns = Array.from({ length: width }, (_, i) => i);
  // The question is the longest column; among the rest, one of references and one of repeated headings.
  const question = columns.reduce((best, i) => (average(i) > average(best) ? i : best), 0);
  const rest = columns.filter((i) => i !== question && column(i).some(Boolean));
  const id = rest.find((i) => column(i).filter(Boolean).every((c) => ID.test(c)));
  const section = rest.find((i) => i !== id && i < question && new Set(column(i).filter(Boolean)).size < body.length);
  let current: string | null = null;
  return body.flatMap((r) => {
    if (section !== undefined && r[section]) current = r[section]!;
    const t = r[question];
    return t ? [{ text: t, section: current, vendor_question_id: (id !== undefined && r[id]) || null }] : [];
  });
}

export function parseQuestions(input: string): PastedQuestion[] {
  const text = input.replace(/\r\n?/g, "\n").trim();
  if (!text) return [];
  const lines = text.split("\n").map((l) => l.trim());
  const filled = lines.filter(Boolean);
  if (filled.filter((l) => l.includes("\t")).length > filled.length / 2) return fromTable(text);

  const starts = (l: string) => (filled.length > 1 ? NUMBERED : DOTTED).test(l);
  const numbered = filled.filter((l) => starts(l) || BULLET.test(l)).length;
  // In a numbered or bulleted list, a line without a marker continues the question above it.
  const list = numbered >= 2 && numbered >= filled.length / 4;
  const out: PastedQuestion[] = [];
  let section: string | null = null;
  let gap = true;
  for (const line of lines) {
    if (!line) {
      gap = true;
      continue;
    }
    const marked = starts(line) || BULLET.test(line);
    const title = filled.length > 1 && !marked ? heading(line) : null;
    if (title) section = title;
    else if (list && !marked && out.length && !gap) out[out.length - 1]!.text += ` ${clean(line)}`;
    else if (list && !marked && gap && line.length <= 80 && !line.includes("?")) section = clean(line);
    else {
      const m = list || filled.length === 1 ? (filled.length > 1 ? NUMBERED : DOTTED).exec(line) : null;
      const body = clean(line.slice(m ? m[0].length : 0).replace(BULLET, ""));
      if (body) out.push({ text: body, section, vendor_question_id: m ? m[1]! : null });
    }
    gap = false;
  }
  return out;
}
