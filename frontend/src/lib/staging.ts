// Files chosen for import, described before anything is stored.
import { isSystemFile, listZip, type ZipEntry } from "./zip";

export type FileKind = "readable" | "archive" | "unreadable";

export interface Staged {
  key: string;
  file: File;
  kind: FileKind;
  /** What is inside an archive; null when that can only be told after upload. */
  entries?: ZipEntry[] | null;
}

const READABLE = ["csv", "tsv", "txt"];
const KNOWN: Record<string, string> = { pdf: "PDF", xlsx: "Excel", xlsm: "Excel", xls: "Excel", docx: "Word", doc: "Word", json: "JSON", xml: "XML", html: "HTML", zip: "ZIP" };

const extension = (name: string) => (name.includes(".") ? name.slice(name.lastIndexOf(".") + 1).toLowerCase() : "");

export function kindOf(name: string, insideArchive = false): FileKind {
  const ext = extension(name);
  if (ext === "zip") return insideArchive ? "unreadable" : "archive";
  // A file without a known type is tried: the server reads the content, not the name.
  return READABLE.includes(ext) || !KNOWN[ext] ? "readable" : "unreadable";
}

export const typeLabel = (name: string): string => KNOWN[extension(name)] ?? (extension(name).toUpperCase() || "Unknown type");

export async function stage(files: File[]): Promise<Staged[]> {
  return Promise.all(
    files
      .filter((f) => !isSystemFile(f.name))
      .map(async (file): Promise<Staged> => {
        const kind = kindOf(file.name);
        return { key: `${file.name}:${file.size}:${file.lastModified}`, file, kind, ...(kind === "archive" ? { entries: await listZip(file) } : {}) };
      }),
  );
}

export interface StagedSummary {
  readable: number;
  /** Type → how many of them can't be read. */
  unreadable: [string, number][];
  /** Archives whose contents are only known after upload. */
  unknownArchives: number;
}

export function summarize(items: Staged[]): StagedSummary {
  const unreadable = new Map<string, number>();
  let readable = 0;
  let unknownArchives = 0;
  const count = (name: string, kind: FileKind) => {
    if (kind === "unreadable") unreadable.set(typeLabel(name), (unreadable.get(typeLabel(name)) ?? 0) + 1);
    else readable++;
  };
  for (const i of items) {
    if (i.kind !== "archive") count(i.file.name, i.kind);
    else if (!i.entries) unknownArchives++;
    else for (const e of i.entries) count(e.name, kindOf(e.name, true));
  }
  return { readable, unreadable: [...unreadable].sort((a, b) => b[1] - a[1]), unknownArchives };
}

/** A name for the import the operator can keep: from a single file or archive, else from the day. */
export function suggestName(items: Staged[], now = new Date()): string {
  if (items.length === 1) {
    const base = items[0]!.file.name.replace(/\.[^.]+$/, "").replace(/[_.]+|(?<!\d)-|-(?!\d)/g, " ").replace(/ +/g, " ").trim();
    if (base) return base[0]!.toUpperCase() + base.slice(1);
  }
  return `Past questionnaires, ${now.toLocaleDateString(undefined, { dateStyle: "medium" })}`;
}

const GENERIC = /^(vendor|supplier|security|infosec|information|privacy|due|risk|review|questionnaires?|assessments?|answers?|responses?|final|copy|draft|past|customer|client|rfp|sig|caiq|v\d+|\d.*)$/i;

/** Customers as file names spell them, when most names clearly start with one: "Acme_security_2024.csv".
 *  A suggestion for a person to accept, never recorded by itself. */
export function customersFromNames(files: { id: string; name: string }[]): Map<string, string> {
  const found = new Map<string, string>();
  for (const f of files) {
    const base = f.name.slice(f.name.lastIndexOf("/") + 1).replace(/\.[^.]+$/, "");
    const cut = base.search(/_| - | – /);
    const first = cut > 0 ? base.slice(0, cut).trim() : "";
    if (first.length > 1 && !GENERIC.test(first)) found.set(f.id, first);
  }
  const distinct = new Set(found.values()).size;
  // Several starts, and starts that repeat: that is a naming habit, not chance. Files that start with an
  // ordinary word ("security_questionnaire_12.csv") stay unnamed.
  return distinct >= 2 && distinct <= found.size * 0.7 ? found : new Map();
}

/** Everything that was dropped, folders included. */
export async function droppedFiles(data: DataTransfer): Promise<File[]> {
  const entries = Array.from(data.items)
    .map((i) => i.webkitGetAsEntry?.())
    .filter((e): e is FileSystemEntry => !!e);
  if (!entries.some((e) => e.isDirectory)) return Array.from(data.files);
  const walk = async (entry: FileSystemEntry): Promise<File[]> => {
    if (entry.isFile) return [await new Promise<File>((ok, no) => (entry as FileSystemFileEntry).file(ok, no))];
    const reader = (entry as FileSystemDirectoryEntry).createReader();
    const children: FileSystemEntry[] = [];
    // A directory is handed over in pieces; an empty piece ends it.
    for (;;) {
      const piece = await new Promise<FileSystemEntry[]>((ok, no) => reader.readEntries(ok, no));
      if (!piece.length) break;
      children.push(...piece);
    }
    return (await Promise.all(children.map(walk))).flat();
  };
  return (await Promise.all(entries.map(walk))).flat();
}
