# X3 — Import worth watching

Status: **Tested** on synthetic data. Not Independently verified (D19).

Scenario: one ZIP of 46 synthetic files (generator profile `q50`, seed 1, its two inner archives removed),
from an empty workspace.

## 1. Before and now

| | Before | Now |
|---|---|---|
| Before files can be chosen | Name an import, decide on a customer | Nothing. Drop files, folders or a ZIP on the page |
| What is inside a ZIP | Known after the import | Listed in the browser before anything is stored, with the files that can't be read |
| Steps from empty page to import | 4 (name, start, choose, wait) | 2 (drop, Import) |
| While it runs | A count of files still processing | Files done, answers already searchable, safe to leave the page |
| First thing shown when done | Four counters and a reconciliation table | "3,668 past answers from 40 questionnaires" and the next step |
| `pricing_sheet.csv` (no question column) | Waits forever | Says why; *Leave out* with a reason, *Undo*, *Bring back* |
| Unsupported files | Counted as files to resolve | Listed with the reason; nothing waits for them |
| Customers | Unknown for all 40 | One click names 28 from their file names; the rest stay unknown |

## 2. Measured

| | Before | Now |
|---|---|---|
| Worker time per file (about 90 answers) | 315 ms | 85 ms |
| 46 files, from choosing the ZIP to done | 16.7 s | 5.7 s |
| Decisions needed | 1, with no way to make it | 1 |

Each answer's restriction check cost several queries and recomputed word stems; both are now done once.
The stored result is the same.

## 3. Checks

| Check | Where |
|---|---|
| Left out and brought back: reason, note, actor, prior state and both events kept; original untouched | `test_import_exclusion.py` |
| Only files that gave no answers; a mixed request changes nothing | same |
| The same file in a later import does not ask again | same |
| A layout confirmed meanwhile never undoes an exclusion, and applies on restore | same |
| Every file still in exactly one state, totals agree | same, `test_m3_history.py` |
| Each waiting file says why; each import says what it holds and whether the analysis covers it | `test_import_exclusion.py` |
| Archive contents, unreadable types, names and customers in the browser | `staging.test.ts` |
| The journey in a browser, with accessibility checks in light and dark | `e2e/m3.spec.ts` |

Backend suite, frontend unit tests, type check, lint and import contracts pass. Viewed at 1100, 1280 and
1440 px, light and dark (`x3/shots/`).

**Found while walking it in a browser**, and fixed: an upload that finished between two refreshes left the
page saying "No files yet" although 40 questionnaires had been imported.

## 4. Limits

- PDF, Word and Excel files still can't be read. Most real history is in Excel, so this is the largest
  remaining gap for a first import (`11-questionnaire-format-subsystem.md`).
- Uploads stop if the browser tab is closed; the page warns first. Files already sent are kept.
