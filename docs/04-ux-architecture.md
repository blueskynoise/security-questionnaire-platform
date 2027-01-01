# 04 — UX Architecture and Design Direction

Status: **Planning**.

## 1. Design direction

**Calm, dense and precise.** This is a tool for people who spend hours a day in it.

- Dense information with generous line-height. Neutral surfaces. Color is used sparingly: the workspace's brand color for the main action, the current place and progress; status colors only for status, eligibility and risk.
- Text first. Every badge has a text label; color is never the only signal.
- Provenance is always one click away. Any statement on screen can answer "where did this come from and is it approved?"
- Restraint in the interface too: no decorative charts, no vanity counters, no gamification.

## 2. Design system (built in M1, before any feature screens)

- **Tokens.** CSS variables consumed by Tailwind: color roles (`bg`, `surface`, `surface-raised`, `border`, `text`, `text-muted`, `accent`, `success`, `warning`, `danger`, `info`), spacing (4 px base), radius, type scale (13/14/16/20/24), elevation, motion (≤150 ms, honors `prefers-reduced-motion`). Light and dark themes are defined as token sets. Both are validated for AA contrast in CI. The default set lives in `tokens.css`; a workspace's own colors, logos, typeface and corners replace it at run time (see the [branding guide](branding.md)).
- **Base components** (shadcn/ui, owned in the repository): Button, IconButton, Input, Textarea, Select, Combobox (with inline "create new"), Checkbox, Tabs, Dialog, Sheet, Popover, Tooltip, Toast, Command palette, Badge, Skeleton, EmptyState, ErrorState, KeyboardHint.
- **Domain components:**
  - `StatusBadge`: knowledge status, answer status, request status.
  - `EligibilityBadge`: eligible, or not eligible with the reason as text — "Stale", "NDA required", "Disclosure unknown".
  - `DisclosureBadge`.
  - `ProvenanceList`: sources with display IDs, dates and origin labels.
  - `HistoricalAnswerCard`: always labeled "Previously communicated · not verified".
  - `ValidationFlags`.
  - `MetricTile`: value, *n*, definition tooltip, an "unavailable because…" state, and a link to drill down.
  - `DataTable`: TanStack Table wrapper with sort, filter, column visibility, row selection, bulk-action bar, virtualization and saved views.
  - `DiffView`: compares answer or interpretation versions.
- **States** are designed for every component: loading (skeleton), empty (an explanation and the next action), error (what happened, whether anything was saved, retry), permission denied, and offline or conflict (409 with a merge view).

## 3. Information architecture

A persistent left sidebar, which can collapse to icons. Groups:

```
WORK          Overview · Questionnaires · Review queue · SME requests
KNOWLEDGE     Corpus · Imports
INSIGHTS      Health · Analytics · Recommendations          (one area, three tabs initially — see 00 S13)
SYSTEM        Integrations · Settings
```

- **As built, the sidebar lists only areas that exist**, without group headings, which would outnumber the links. Planned areas can be found in the command palette, marked "Not built yet". Headings return when there are enough areas to need them.
- **There is no top bar.** The sidebar holds the logo, search with the command palette (`⌘K`/`Ctrl+K`), Settings at the bottom, and the account menu, which includes the light and dark mode choice. Pages get the full height. Below 768 px the sidebar becomes a drawer.
- **Demo deployments** show a non-dismissible banner, "SYNTHETIC DEMONSTRATION DATA — not a real organization", in a dedicated color that production never uses.
- **SME role users** see only "My requests" and a minimal profile.

## 4. Screens

| Area | Purpose | Key elements |
|---|---|---|
| Overview | "What needs me today?" | Open questionnaires by due date and progress; my assigned questions; review queue count; SME requests awaiting me (interpretations to review); top three open recommendations. Each item links to where the work is done |
| Questionnaires (list) | Find and triage | Table: title, customer, due date, progress bar (approved/total), dispositions mix, owner. Filters: status, due window, scope. Bulk: archive, export |
| **Questionnaire workspace** | The high-frequency surface | See §5 |
| Review queue | Approve knowledge changes | Tabs: Proposals (recurrence, explicit and live-demand routes, each labeled), Draft revisions, Reverification, **Attention** (a bounded list of rare risk-flagged statements; dismiss or promote; not counted as backlog). Side-by-side: proposed statement, cluster members with dates and customers, flags, conflicting clusters. Actions: accept, edit and accept, reject, defer, set metadata inline. Keyboard driven |
| SME requests | Native collaboration | Table of requests with status, owner (or **Unassigned**), age (elapsed), linked question count. Actions: add questions to a request, merge related requests, route (person picker with inline creation). Detail: linked questions, message thread with verbatim SME text, interpretation versions with diff, compliance review controls, reroute |
| SME inbox (SME role) | Low cognitive load | One card per request: a short question in plain language, a reply box ("A sentence or two is fine"), and for confirmations, the proposed customer-facing wording with buttons **Accurate** / **Needs correction** / **Not sure** / **Not me — ask…** |
| Corpus | Browse and maintain knowledge | Table: ID, statement, status, maintenance, eligibility, owner, last verified, uses (90 days), scope. Facets. Item page: current revision, revision history with diff, approvals, sources, usage list, reverification flags |
| Imports | Historical and live intake | Batch list. Batch detail: file table (parsed, duplicate, failed, unsupported format, with reason); "Recognized template X (v3)" or "Template changed — revalidate" with a header diff; reconciliation bar by record kind that must sum to total; **Confirm structure** editor (dialect preview, header row selector, column role pickers with confidence, write-authorized toggles, constraint configuration, combine rule preview); records filterable by kind and status |
| Export | Return the completed template | A dialog from the workspace with three choices: original template, working export ("incomplete" badge; the filename carries a WORKING-INCOMPLETE suffix) or completed export; validation results grouped by check (11 §5.4), each linking to the question to fix; formula-like value resolutions; a field-level preview of exactly which cells change ("replaces existing value" highlighted); a compatibility label ("Structure preserved" or "Verified reimport…"); download. Optional "Record reimport outcome" afterwards |
| Insights · Health | Corpus maintenance view | Freshness, demand-weighted freshness, unassigned ownership among demanded items, open contradictions, unused knowledge, reverification backlog. Every tile drills down to the list |
| Insights · Analytics | Operations metrics | Core metrics (07) with window selector, trend lines, *n* shown, definitions on hover, "unavailable" states. Post-questionnaire analyses list |
| Insights · Recommendations | Optimization backlog | Each recommendation: kind, plain-language rationale, evidence (links to events and records), suggested action, accept, dismiss (optional note), or "take no action" |
| Integrations | Optional adapters | AI provider: destination, region, retention terms, enabled purposes, test call. Embeddings. Slack: Socket Mode or HTTP, workspace connection, channel defaults, user mapping. Credentials are write-only (masked after saving) |
| Settings | Workspace administration | Users and people, roles, approval policy, freshness defaults, recurrence threshold, budgets, retention, scopes taxonomy, data export, audit log viewer |

## 5. Questionnaire workspace

```
┌ header: title · customer · due · NDA: yes/no/unknown · scope chips · progress · [Generate drafts ▾] [Export ▾] [Complete] ┐
├─────────────── question list ───────┬──────────── answer ─────────────────────┬────────── evidence ──────────────┤
│ filter: All | Open | Drafted |      │ Q-0123 · Section 4.2 · ↑/↓ k/j          │ Tabs: Knowledge | History | SME  │
│ Needs SME | Approved | Flagged      │ "Is MFA enforced for all users?"         │                                  │
│ ▸ 4.1 Access control                │ Interpretation: asks enforcement +       │ Knowledge (eligible)             │
│   ● Q-0122  approved                │ universal scope (AI, collapsible)        │  KN-0007 SSO with MFA enforced   │
│   ◐ Q-0123  drafted  ⚑1             │ Choice: [Yes][No][Partial][N/A]           │   for workforce accounts  ✓ ext  │
│   ○ Q-0124  open                    │ ┌─────────────────────────────────────┐  │   [Insert] [Open]                │
│ …                                   │ │ draft text  ¹ ²  (citations in margin│  │ Not eligible                     │
│                                     │ └─────────────────────────────────────┘  │  KN-0031 MFA supported for end   │
│ bulk select → Assign · Generate ·   │ ⚑ Universal claim not supported by       │   users — scope mismatch         │
│ Request SME (grouped) · Mark N/A    │   cited knowledge (validator)            │ History (not verified) 6 matches │
│                                     │ [Approve ⏎] [Answer manually m]          │  HIST-0412 · 2026-03 · "Yes,     │
│                                     │ [Ask SME s] [Versions v]                 │   all users" ⚑ conflicts (2)     │
└─────────────────────────────────────┴─────────────────────────────────────────┴──────────────────────────────────┘
```

- **Navigation** never leaves the page. The URL tracks the selected question, so it can be shared and the back button works.
- **Generating drafts** runs in the background. Each question shows a progress state, and the user keeps working meanwhile.
- **Manual first is fine.** The editor is always editable. Typing in it while a draft is pending cancels the draft and records a bypass.
- **Persistence decision.** When an answer cites no knowledge and is approved, an unobtrusive control shows "Keep as: **Archive only** (default) · Reuse on demand · Promote · Update KN-…". No dialog interrupts approval.
- **Keyboard map:**

| Keys | Action |
|---|---|
| `j` / `k` | Next / previous question |
| `⏎` (in list) | Focus the editor |
| `⌘⏎` | Approve |
| `m` | Answer manually |
| `g` | Generate draft |
| `s` | Request SME |
| `i` | Insert the highlighted evidence |
| `1`–`4` | Choose an option |
| `v` | Versions |
| `n` | Mark N/A |
| `/` | Search |
| `?` | Shortcut help |

  Shortcuts are disabled while focus is in a text field, except those using `⌘`.

## 6. Empty, first-run and error states

- **Fresh production workspace.** The Overview shows three starting paths: "Import historical questionnaires", "Start a questionnaire", "Invite your team". There are no example data or placeholder charts.
- **Insights with insufficient data:** "No completed live questionnaires yet. Metrics appear after the first questionnaire is completed." Values are never shown as 0 when they are unavailable.
- **AI not configured.** The Generate button is replaced by "AI drafting is off · Configure" (shown to administrators only). All manual flows work.
- **Errors:** say what failed, whether the user's work was saved (autosave status is always visible in the editor), and the next step. An import failure is shown per file with the parser's reason.

## 7. Accessibility and responsiveness

- WCAG 2.2 AA: visible focus, logical focus order, ARIA landmarks, labeled controls, live regions for background job status, minimum 24 px targets, and no information conveyed only by color.
- Screen-reader text for status badges and citation markers.
- Layout breakpoints:
  - ≥1280 px: three panes.
  - 1024–1279 px: the evidence panel becomes a toggleable sheet.
  - <1024 px: one pane with a list/answer/evidence switcher.
  - Mobile: supported for the SME inbox and for reading dashboards. Full questionnaire work is designed for desktop.
- axe-core checks run in Playwright on every primary screen, in both themes.
