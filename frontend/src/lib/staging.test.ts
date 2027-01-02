import { describe, expect, it } from "vitest";
import { customersFromNames, kindOf, stage, suggestName, summarize } from "./staging";
import { listZip } from "./zip";

/** A stored (uncompressed) archive, built by hand so the test does not depend on the reader it tests. */
function zip(files: Record<string, string>): File {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [];
  const index: Uint8Array[] = [];
  let at = 0;
  for (const [name, text] of Object.entries(files)) {
    const n = enc.encode(name);
    const d = enc.encode(text);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint32(18, d.length, true);
    local.setUint32(22, d.length, true);
    local.setUint16(26, n.length, true);
    const entry = new DataView(new ArrayBuffer(46));
    entry.setUint32(0, 0x02014b50, true);
    entry.setUint16(8, 0x800, true);
    entry.setUint32(20, d.length, true);
    entry.setUint32(24, d.length, true);
    entry.setUint16(28, n.length, true);
    entry.setUint32(42, at, true);
    parts.push(new Uint8Array(local.buffer), n, d);
    index.push(new Uint8Array(entry.buffer), n);
    at += 30 + n.length + d.length;
  }
  const size = index.reduce((a, p) => a + p.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, Object.keys(files).length, true);
  end.setUint16(10, Object.keys(files).length, true);
  end.setUint32(12, size, true);
  end.setUint32(16, at, true);
  return new File([...parts, ...index, new Uint8Array(end.buffer)] as BlobPart[], "years_of-questionnaires.zip");
}

describe("files chosen for import", () => {
  it("lists an archive without unpacking it, leaving out folders and system files", async () => {
    const entries = await listZip(zip({ "2024/acme.csv": "a", "2024/": "", "__MACOSX/._acme.csv": "x", "notes–ü.pdf": "p" }));
    expect(entries?.map((e) => e.name)).toEqual(["2024/acme.csv", "notes–ü.pdf"]);
    expect(entries?.[0]?.size).toBe(1);
  });

  it("says it can't tell when the index is unreadable", async () => {
    expect(await listZip(new File(["not a zip at all, just some text that is long enough"], "x.zip"))).toBeNull();
    expect(await listZip(new File([], "empty.zip"))).toBeNull();
  });

  it("counts what will be read and what can't, inside archives too", async () => {
    const items = await stage([zip({ "a.csv": "", "b.csv": "", "c.pdf": "", "d.xlsx": "", "inner.zip": "" }), new File(["q"], "one.csv"), new File(["q"], "old.pdf"), new File([""], ".DS_Store")]);
    expect(summarize(items)).toEqual({ readable: 3, unreadable: [["PDF", 2], ["Excel", 1], ["ZIP", 1]], unknownArchives: 0 });
  });

  it("tries a file whose type it does not know", () => {
    expect(kindOf("answers")).toBe("readable");
    expect(kindOf("answers.dat")).toBe("readable");
    expect(kindOf("answers.zip")).toBe("archive");
  });

  it("recognizes a habit of starting file names with the customer, and nothing less", () => {
    const named = (...names: string[]) => customersFromNames(names.map((name, i) => ({ id: String(i), name })));
    const acme = named("2024/Acme-Synth_review_1.csv", "Acme-Synth_review_2.csv", "Globex_dd.csv", "Globex_dd_v2.csv");
    expect([...acme.values()]).toEqual(["Acme-Synth", "Acme-Synth", "Globex", "Globex"]);
    expect(named("security_1.csv", "security_2.csv", "vendor_1.csv", "vendor_2.csv").size).toBe(0);
    expect(named("one_a.csv", "two_b.csv", "three_c.csv").size).toBe(0);
    expect(named("2024_a.csv", "2025_a.csv", "2025_b.csv").size).toBe(0);
  });

  it("suggests a name from the only file, else from the day", async () => {
    const one = await stage([new File(["q"], "acme_2024-security.csv")]);
    expect(suggestName(one)).toBe("Acme 2024 security");
    expect(suggestName(await stage([new File(["q"], "past_questionnaires_2024-2026.zip")]))).toBe("Past questionnaires 2024-2026");
    expect(suggestName([...one, ...one], new Date(2027, 0, 2))).toMatch(/^Past questionnaires, .*2027/);
  });
});
