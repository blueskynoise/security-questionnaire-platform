import type { ReactNode } from "react";

const SMALL = new Set("a an and are as at be by do for from how in is it of on or our the to we what with you your".split(" "));
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Marks the searched words where they occur, whatever ending they have there. */
export function marked(text: string, query: string): ReactNode {
  const words = [...new Set(query.toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) ?? [])].filter((w) => !SMALL.has(w));
  if (!words.length) return text;
  const stems = words.map((w) => esc(w.length > 4 ? w.replace(/(ies|ing|ion|ed|es|s|y|e)$/, "") : w));
  const re = new RegExp(`((?<![\\p{L}\\p{N}])(?:${stems.join("|")})[\\p{L}\\p{N}]*)`, "giu");
  return text.split(re).map((p, i) =>
    i % 2 ? (
      <mark key={i} className="rounded-sm bg-accent-subtle text-fg">
        {p}
      </mark>
    ) : (
      p
    ),
  );
}
