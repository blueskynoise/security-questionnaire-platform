import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ChevronRight, Pencil, RotateCcw, Search } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { AiAccessLine } from "../../components/AiReadiness";
import { GrantGate } from "../../components/GrantGate";
import { Badge } from "../../components/ui/Badge";
import { Button, buttonClass, IconButton } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock, PermissionDenied } from "../../components/ui/Feedback";
import { Field, Input } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { Card, PageHeader, ProgressBar } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { api, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDate, formatDateTime, formatNumber, plural } from "../../lib/format";
import { EXCLUSION_REASONS, HISTORY_KEY, historyApi, META_SOURCE, type ExclusionReason, type HistoryFile, type IngestState, type Reconciliation, type WaitingFor } from "../../lib/history";
import { formatBytes, type ImportResult } from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { customersFromNames } from "../../lib/staging";
import { retryUpload, startUploads, useUploads } from "../../lib/uploads";
import { ConfirmStructure } from "../questionnaires/Import";
import { DropTarget, FilePicker } from "./Imports";

const ACTIVE: IngestState[] = ["queued", "processing"];

const WAITING: Record<WaitingFor, string> = {
  no_question_column: "No column looks like questions, so this may not be a questionnaire.",
  encoding: "Some characters may have been read wrongly. Check them before importing.",
  changed_layout: "It looks like a layout you confirmed before, but its columns have changed.",
  unsure: "It isn't clear which columns hold the questions and answers.",
};

const ARCHIVE_PROBLEM: [RegExp, string][] = [
  [/^not_a_readable_archive/, "This archive is damaged or isn't a ZIP file."],
  [/^too_many_entries/, "This archive holds too many files. Split it into smaller ones."],
  [/^too_large_uncompressed/, "This archive is too large once unpacked. Split it into smaller ones."],
];

const SKIPPED: Record<string, string> = {
  system_metadata_file: "system files",
  unsafe_path: "files with an unsafe path",
  encrypted_entry: "password-protected files",
  entry_too_large: "files over the size limit",
  suspicious_compression_ratio: "files that unpack to a suspicious size",
};

export const fileName = (f: { entry_name?: string | null; filename: string | null }) => f.entry_name ?? f.filename ?? "Unnamed file";

function problemOf(f: HistoryFile): string {
  if (f.state === "awaiting_mapping") return WAITING[f.waiting_for ?? "unsure"];
  if (f.state === "duplicate") {
    const o = f.original;
    const where = o?.import ? `in “${o.import.label}”` : "in this import";
    if (!o) return "The same file was imported earlier.";
    return o.state === "excluded" ? `The same file as ${o.name} ${where}, which was left out.` : `The same file as ${o.name} ${where}. Its answers are counted once.`;
  }
  const message = f.error?.message ?? "It could not be read.";
  return ARCHIVE_PROBLEM.find(([re]) => re.test(message))?.[1] ?? `${message}${f.error?.line ? ` (line ${f.error.line})` : ""}.`.replace(/\.\.$/, ".");
}

function RenameDialog({ open, id, label, onClose }: { open: boolean; id: string; label: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [value, setValue] = useState(label);
  const save = useMutation({
    mutationFn: () => historyApi.rename(id, value),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: HISTORY_KEY });
      onClose();
    },
  });
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()} title="Rename this import">
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Name">
          <Input value={value} onChange={(e) => setValue(e.target.value)} maxLength={300} autoFocus />
        </Field>
        {save.error && <Alert tone="danger">{save.error.message}</Alert>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!value.trim()}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Leave files out of the import: why is asked, the originals are kept, and it can be undone. */
export function LeaveOutDialog({ files, onClose, onDone }: { files: HistoryFile[]; onClose: () => void; onDone?: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [reason, setReason] = useState<ExclusionReason>("not_a_questionnaire");
  const [note, setNote] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: HISTORY_KEY });
  const ids = files.map((f) => f.id);
  const leave = useMutation({
    mutationFn: () => historyApi.exclude({ ids, reason, note: note.trim() || null }),
    onSuccess: async () => {
      await refresh();
      const undo = () => void historyApi.restore(ids).then(refresh);
      toast(files.length === 1 ? `${fileName(files[0]!)} left out.` : `${files.length} files left out.`, "success", { label: "Undo", onClick: undo });
      setNote("");
      onClose();
      onDone?.();
    },
  });
  return (
    <Dialog open={files.length > 0} onOpenChange={(o) => !o && onClose()} title={files.length > 1 ? `Leave out ${files.length} files?` : "Leave this file out?"}>
      <form
        className="flex flex-col gap-4 text-sm"
        onSubmit={(e) => {
          e.preventDefault();
          leave.mutate();
        }}
      >
        <p className="text-fg-muted">
          <strong className="font-medium break-all text-fg">{files.map(fileName).slice(0, 3).join(", ")}{files.length > 3 && ` and ${files.length - 3} more`}</strong> will no longer wait for you. The original is kept, and you can bring it back at any time.
        </p>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1.5 font-medium text-fg">Why?</legend>
          {(Object.entries(EXCLUSION_REASONS) as [ExclusionReason, string][]).map(([k, label]) => (
            <label key={k} className="flex items-center gap-2 text-fg">
              <input type="radio" name="reason" value={k} checked={reason === k} onChange={() => setReason(k)} className="accent-accent" />
              {label}
            </label>
          ))}
        </fieldset>
        <Field label={reason === "other" ? "Reason" : "Note (optional)"}>
          <Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
        </Field>
        {leave.error && <Alert tone="danger">{leave.error.message}</Alert>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={leave.isPending} disabled={reason === "other" && !note.trim()}>
            Leave out
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function Section({ id, title, aside, children }: { id: string; title: string; aside?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={id} className="text-sm font-semibold text-fg">
          {title}
        </h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Uploading({ importId }: { importId: string }) {
  const uploads = useUploads(importId);
  const open = uploads.filter((u) => u.state !== "done");
  if (!open.length) return null;
  const total = uploads.reduce((a, u) => a + u.size, 0);
  const sent = uploads.reduce((a, u) => a + u.sent, 0);
  const refused = open.filter((u) => u.state === "refused");
  const going = open.length - refused.length;
  return (
    <Card className="flex flex-col gap-3 px-5 py-4">
      {going > 0 && (
        <>
          <p className="text-sm font-medium text-fg" aria-live="polite">
            Uploading {plural(going, "file")}
          </p>
          <ProgressBar value={sent} total={total} />
          <p className="text-xs text-fg-muted tabular-nums">
            {formatBytes(sent)} of {formatBytes(total)}. You can keep working while this finishes.
          </p>
        </>
      )}
      <ul className="flex flex-col gap-1.5 text-sm">
        {open.slice(0, 8).map((u) => (
          <li key={u.id} className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="min-w-0 flex-1 truncate text-fg">{u.name}</span>
            {u.state === "refused" ? (
              <>
                <span className="text-danger">{u.error}</span>
                <Button size="sm" icon={<RotateCcw size={12} aria-hidden="true" />} onClick={() => retryUpload(importId, u.id)}>
                  Try again
                </Button>
              </>
            ) : (
              <span className="text-xs text-fg-muted tabular-nums">{u.state === "waiting" ? "Waiting" : `${Math.round((u.sent / Math.max(1, u.size)) * 100)}%`}</span>
            )}
          </li>
        ))}
        {open.length > 8 && <li className="text-xs text-fg-muted">and {open.length - 8} more</li>}
      </ul>
    </Card>
  );
}

const YEAR_MONTH = new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric", timeZone: "UTC" });

/** What this import is worth, and the one thing to do next. */
function Outcome({ r }: { r: Reconciliation }) {
  const s = r.summary;
  const files = r.files.filter((f) => f.state !== "expanded");
  const active = files.filter((f) => ACTIVE.includes(f.state)).length;
  const answers = s.historical_answers;
  const customers = new Set(r.files.map((f) => f.metadata.customer_name?.value).filter(Boolean));
  const dates = r.files.flatMap((f) => (f.state === "extracted" && f.metadata.answered_on ? [f.metadata.answered_on.value.slice(0, 7)] : [])).sort();
  const month = (v: string) => YEAR_MONTH.format(new Date(`${v}-01T00:00:00Z`));
  const facts = [
    dates.length > 0 && (dates[0] === dates.at(-1) ? month(dates[0]!) : `${month(dates[0]!)} to ${month(dates.at(-1)!)}`),
    customers.size > 0 && plural(customers.size, "customer"),
    s.copies_or_revisions > 0 && `${plural(s.copies_or_revisions, "copy or revision", "copies or revisions")} recognized`,
  ].filter(Boolean);
  if (active > 0) {
    return (
      <Card className="flex flex-col gap-3 px-6 py-5">
        <p className="text-base font-semibold text-fg" aria-live="polite">
          Reading your files: {formatNumber(files.length - active)} of {formatNumber(files.length)} done
        </p>
        <ProgressBar value={files.length - active} total={files.length} />
        <p className="text-sm text-fg-muted">{answers > 0 ? `${plural(answers, "answer")} can already be searched. You can leave this page.` : "You can leave this page."}</p>
      </Card>
    );
  }
  if (answers === 0) return null;
  return (
    <Card className="flex flex-wrap items-center justify-between gap-x-8 gap-y-4 px-6 py-5">
      <div>
        <p className="text-lg font-semibold text-fg">
          {plural(answers, "past answer")} from {plural(s.files_by_state.extracted ?? 0, "questionnaire")}
        </p>
        <p className="mt-0.5 text-sm text-fg-muted">{[...facts, "ready to search"].join(" · ")}</p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Link to="/review?tab=history" className={buttonClass("secondary")}>
          <Search size={14} aria-hidden="true" /> Search them
        </Link>
        <NextStep analysis={r.analysis} />
      </div>
    </Card>
  );
}

function NextStep({ analysis }: { analysis: Reconciliation["analysis"] }) {
  const [to, label] = analysis.covered ? ["/review", "Review suggested statements"] : ["/review?tab=runs", analysis.running ? "See the analysis" : "Find recurring answers"];
  return (
    <Link to={to!} className={buttonClass("primary")}>
      {label} <ArrowRight size={14} aria-hidden="true" />
    </Link>
  );
}

/** Files only a person can settle. Files with the same unrecognized columns are one decision. */
function NeedsYou({ files, canAct, onLeaveOut }: { files: HistoryFile[]; canAct: boolean; onLeaveOut: (f: HistoryFile[]) => void }) {
  const qc = useQueryClient();
  const retry = useMutation({ mutationFn: historyApi.retry, onSuccess: () => qc.invalidateQueries({ queryKey: HISTORY_KEY }) });
  const groups = useMemo(() => {
    const by = new Map<string, HistoryFile[]>();
    for (const f of files) {
      const key = f.state === "awaiting_mapping" && f.template_fingerprint ? f.template_fingerprint : f.id;
      by.set(key, [...(by.get(key) ?? []), f]);
    }
    return [...by.values()];
  }, [files]);
  if (!groups.length) return null;
  return (
    <Section id="needs-h" title={files.length === 1 ? "1 file needs you" : `${files.length} files need you`}>
      <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface shadow-card">
        {groups.map((g) => {
          const f = g[0]!;
          const waiting = f.state === "awaiting_mapping";
          const notOne = f.waiting_for === "no_question_column";
          const choose = (
            <Link key="choose" to={`/imports/files/${f.id}`} className={buttonClass("secondary", "sm")}>
              Choose columns
            </Link>
          );
          const leave = (
            <Button key="leave" size="sm" onClick={() => onLeaveOut(g)}>
              Leave out
            </Button>
          );
          return (
            <li key={f.id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 px-5 py-3.5">
              <div className="min-w-60 flex-1">
                <p className="text-sm font-medium break-all text-fg">
                  {fileName(f)}
                  {g.length > 1 && <span className="font-normal text-fg-muted"> and {plural(g.length - 1, "more file")} with the same columns</span>}
                </p>
                <p className="mt-0.5 text-sm text-fg-muted">{problemOf(f)}</p>
              </div>
              {canAct && (
                <div className="flex gap-2">
                  {waiting ? (
                    notOne ? [choose, leave] : [leave, choose]
                  ) : (
                    <>
                      {leave}
                      <Button size="sm" icon={<RotateCcw size={12} aria-hidden="true" />} onClick={() => retry.mutate(f.id)} loading={retry.isPending && retry.variables === f.id}>
                        Try again
                      </Button>
                    </>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {retry.error && <Alert tone="danger">{retry.error.message}</Alert>}
    </Section>
  );
}

function Disclosure({ summary, children, open }: { summary: ReactNode; children: ReactNode; open?: boolean }) {
  return (
    <details className="group rounded-lg border border-border bg-surface shadow-card" open={open}>
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-lg px-5 py-3.5 text-sm text-fg hover:bg-surface-sunken [&::-webkit-details-marker]:hidden">
        <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-fg-muted transition-transform group-open:rotate-90" />
        {summary}
      </summary>
      <div className="border-t border-border">{children}</div>
    </details>
  );
}

/** Files that gave no answers, and why. Nothing here waits for anyone. */
function NoAnswers({ files, skipped, canAct }: { files: HistoryFile[]; skipped: { name: string; reason: string }[]; canAct: boolean }) {
  const qc = useQueryClient();
  const restore = useMutation({ mutationFn: (id: string) => historyApi.restore([id]), onSuccess: () => qc.invalidateQueries({ queryKey: HISTORY_KEY }) });
  const notable = skipped.filter((s) => s.reason !== "system_metadata_file");
  if (!files.length && !notable.length) return null;
  const unread = files.filter((f) => f.state === "unsupported" || f.state === "rejected");
  const dup = files.filter((f) => f.state === "duplicate");
  const out = files.filter((f) => f.state === "excluded");
  const parts = [unread.length && `${formatNumber(unread.length)} can't be read`, dup.length && plural(dup.length, "duplicate"), out.length && `${formatNumber(out.length)} left out`, notable.length && `${formatNumber(notable.length)} skipped`].filter(Boolean);
  const label: Partial<Record<IngestState, string>> = { unsupported: "Can't be read", rejected: "Can't be read", duplicate: "Duplicate", excluded: "Left out" };
  return (
    <Disclosure
      summary={
        <span className="flex flex-1 flex-wrap justify-between gap-x-4">
          <span className="font-medium">{plural(files.length + notable.length, "file")} without answers</span>
          <span className="text-fg-muted">{parts.join(" · ")}</span>
        </span>
      }
    >
      <ul className="divide-y divide-border text-sm">
        {[...out, ...unread, ...dup].map((f) => (
          <li key={f.id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-5 py-3">
            <div className="min-w-60 flex-1">
              <p className="break-all text-fg">{fileName(f)}</p>
              <p className="text-xs text-fg-muted">
                {f.exclusion ? `${EXCLUSION_REASONS[f.exclusion.reason]}${f.exclusion.note ? `: ${f.exclusion.note}` : ""}, ${formatDate(f.exclusion.at)}` : problemOf(f)}
              </p>
            </div>
            <Badge>{label[f.state]}</Badge>
            {canAct && f.state === "excluded" && (
              <Button size="sm" onClick={() => restore.mutate(f.id)} loading={restore.isPending && restore.variables === f.id}>
                Bring back
              </Button>
            )}
          </li>
        ))}
        {notable.map((s) => (
          <li key={s.name} className="px-5 py-3">
            <p className="break-all text-fg">{s.name}</p>
            <p className="text-xs text-fg-muted">Skipped inside the archive: {SKIPPED[s.reason] ?? s.reason.replace(/_/g, " ")}</p>
          </li>
        ))}
      </ul>
      {unread.length > 0 && <p className="border-t border-border px-5 py-3 text-xs text-fg-muted">To import answers from PDF, Word or Excel files, save them as CSV and add them here.</p>}
      {restore.error && <Alert tone="danger">{restore.error.message}</Alert>}
    </Disclosure>
  );
}

function CustomerCell({ f, known, canAct }: { f: HistoryFile; known: string; canAct: boolean }) {
  const qc = useQueryClient();
  const now = f.metadata.customer_name;
  const [value, setValue] = useState<string | null>(null);
  const save = useMutation({ mutationFn: (v: string) => historyApi.setCustomers([{ id: f.id, customer_name: v.trim() || null }]), onSuccess: () => qc.invalidateQueries({ queryKey: HISTORY_KEY }) });
  if (!canAct) return <span className={now ? "" : "text-fg-muted"}>{now?.value ?? "Unknown"}</span>;
  const commit = () => {
    if (value !== null && value.trim() !== (now?.value ?? "")) save.mutate(value, { onSuccess: () => setValue(null) });
    else setValue(null);
  };
  return (
    <input
      aria-label={`Customer of ${fileName(f)}`}
      title={save.error ? save.error.message : now ? `Customer, ${META_SOURCE[now.source] ?? now.source}` : undefined}
      placeholder="Unknown"
      list={known}
      maxLength={300}
      value={value ?? now?.value ?? ""}
      onChange={(e) => setValue(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") setValue(null);
      }}
      className={cn("-mx-2 h-7 w-full min-w-32 rounded-sm border bg-transparent px-2 text-sm text-fg placeholder:text-fg-muted hover:border-border focus:border-border-strong", save.error ? "border-danger" : "border-transparent")}
    />
  );
}

/** Offered when the customer is known nowhere but the file names clearly start with one. */
function NamesFromFiles({ files }: { files: HistoryFile[] }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [dismissed, setDismissed] = useState(false);
  const unnamed = useMemo(() => files.filter((f) => !f.metadata.customer_name), [files]);
  const names = useMemo(() => customersFromNames(unnamed.map((f) => ({ id: f.id, name: fileName(f) }))), [unnamed]);
  const refresh = () => qc.invalidateQueries({ queryKey: HISTORY_KEY });
  const use = useMutation({
    mutationFn: () => historyApi.setCustomers([...names].map(([id, customer_name]) => ({ id, customer_name }))),
    onSuccess: async () => {
      const ids = [...names.keys()];
      await refresh();
      toast(`Customers set for ${plural(ids.length, "questionnaire")}.`, "success", {
        label: "Undo",
        onClick: () => void historyApi.setCustomers(ids.map((id) => ({ id, customer_name: null }))).then(refresh),
      });
    },
  });
  if (!names.size || dismissed) return null;
  const distinct = [...new Set(names.values())].sort();
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg border border-border bg-surface px-5 py-3 text-sm">
      <p className="min-w-60 flex-1 text-fg">
        {names.size === files.length ? "The file names seem" : `${formatNumber(names.size)} of ${formatNumber(files.length)} file names seem`} to start with the customer: {distinct.slice(0, 3).join(", ")}
        {distinct.length > 3 && ` and ${distinct.length - 3} more`}.
      </p>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" onClick={() => setDismissed(true)}>
          No
        </Button>
        <Button size="sm" onClick={() => use.mutate()} loading={use.isPending}>
          Use these names
        </Button>
      </div>
      {use.error && <Alert tone="danger">{use.error.message}</Alert>}
    </div>
  );
}

function Imported({ files, canAct, settled }: { files: HistoryFile[]; canAct: boolean; settled: boolean }) {
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false);
  if (!files.length) return null;
  const hits = q.trim() ? files.filter((f) => `${fileName(f)} ${f.metadata.customer_name?.value ?? ""}`.toLowerCase().includes(q.trim().toLowerCase())) : files;
  const shown = all || q.trim() ? hits : hits.slice(0, 12);
  const customers = [...new Set(files.flatMap((f) => f.metadata.customer_name?.value ?? []))].sort();
  return (
    <Section id="imported-h" title={`${plural(files.length, "questionnaire")} imported`} aside={files.length > 12 && <div className="w-60"><Input type="search" aria-label="Filter questionnaires" placeholder="Filter by file or customer" value={q} onChange={(e) => setQ(e.target.value)} /></div>}>
      {canAct && settled && <NamesFromFiles files={files} />}
      <datalist id="known-customers">
        {customers.map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>
      <div className="overflow-x-auto rounded-lg border border-border bg-surface shadow-card" tabIndex={0} role="group" aria-labelledby="imported-h">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-fg-muted">
            <tr>
              <th scope="col" className="px-5 py-2.5 font-medium">File</th>
              <th scope="col" className="min-w-44 px-4 py-2.5 font-medium">Customer</th>
              <th scope="col" className="px-4 py-2.5 font-medium">Answered</th>
              <th scope="col" className="px-5 py-2.5 text-right font-medium">Answers</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((f) => {
              const newer = f.relations.find((r) => r.role === "newer");
              const on = f.metadata.answered_on;
              return (
                <tr key={f.id} className="border-t border-border">
                  <th scope="row" className="w-full max-w-0 min-w-52 px-5 py-2 text-left font-normal text-fg">
                    <span className="block truncate" title={fileName(f)}>
                      {fileName(f)}
                    </span>
                    {newer && <span className="text-xs text-fg-muted">{newer.kind === "copy" ? "A copy" : "A newer version"} of {newer.of}; counted as one source</span>}
                  </th>
                  <td className="px-4 py-2">
                    <CustomerCell f={f} known="known-customers" canAct={canAct} />
                  </td>
                  <td className="px-4 py-2 whitespace-nowrap text-fg-muted" title={on ? META_SOURCE[on.source] : undefined}>
                    {on ? (on.precision === "month" ? YEAR_MONTH.format(new Date(`${on.value}-01T00:00:00Z`)) : formatDate(`${on.value}T12:00:00`)) : "Unknown"}
                  </td>
                  <td className="px-5 py-2 text-right whitespace-nowrap tabular-nums">
                    {formatNumber(f.answers)}
                    {f.unanswered_questions > 0 && <span className="text-fg-muted"> of {formatNumber(f.questions)}</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {hits.length === 0 && <p className="border-t border-border px-5 py-4 text-sm text-fg-muted">No questionnaire matches “{q}”.</p>}
        {shown.length < hits.length && (
          <button type="button" onClick={() => setAll(true)} className="w-full border-t border-border px-5 py-2.5 text-left text-sm text-accent hover:bg-surface-sunken">
            Show all {formatNumber(hits.length)}
          </button>
        )}
      </div>
    </Section>
  );
}

function Details({ r }: { r: Reconciliation }) {
  const s = r.summary;
  const rows: [string, number][] = [
    ["Files, including those inside archives", s.files],
    ["Rows read", s.records],
    ["Question rows", s.question_records],
    ["Headers, sections and blank rows", s.other_records],
    ["Rows that could not be read", s.failed_records],
    ["Questions without an answer", s.unanswered_questions],
    ["Archive entries skipped", s.archive_entries_skipped],
  ];
  return (
    <Disclosure summary={<span className="font-medium">Import details</span>}>
      <div className="flex flex-col gap-4 px-5 py-4">
        <p className="text-sm text-fg-muted">
          Every file and every row is in exactly one place{r.checks.all_hold ? ", and the totals agree." : "."} Started {formatDateTime(r.batch.created_at)}. {r.batch.display_id}
        </p>
        <dl className="grid gap-x-8 text-sm sm:grid-cols-2">
          {rows.map(([label, n]) => (
            <div key={label} className="flex justify-between gap-2 border-b border-border py-2">
              <dt className="text-fg-muted">{label}</dt>
              <dd className="text-fg tabular-nums">{formatNumber(n)}</dd>
            </div>
          ))}
        </dl>
      </div>
    </Disclosure>
  );
}

export function HistoryBatchPage({ session }: { session: SessionInfo }) {
  const { batchId = "" } = useParams();
  const qc = useQueryClient();
  const uploads = useUploads(batchId);
  const uploading = uploads.some((u) => u.state === "waiting" || u.state === "sending");
  const uploaded = uploads.filter((u) => u.state === "done").length;
  const [renaming, setRenaming] = useState(false);
  const [leaving, setLeaving] = useState<HistoryFile[]>([]);
  // An upload can finish between two refreshes, after which nothing else would ask for the new files.
  useEffect(() => {
    if (uploaded) void qc.invalidateQueries({ queryKey: [...HISTORY_KEY, "batch", batchId] });
  }, [uploaded, batchId, qc]);
  const rep = useQuery({
    queryKey: [...HISTORY_KEY, "batch", batchId],
    queryFn: () => historyApi.batch(batchId),
    enabled: can.readHistory(session),
    refetchInterval: (q) => {
      const d = q.state.data as Reconciliation | undefined;
      return uploading || d?.files.some((f) => ACTIVE.includes(f.state)) ? 1200 : false;
    },
  });
  if (!can.readHistory(session)) return <GrantGate grant="curation_access" session={session} />;
  const allowed = can.importHistory(session);
  const r = rep.data;
  const add = (files: File[]) => {
    startUploads(batchId, files);
    void qc.invalidateQueries({ queryKey: [...HISTORY_KEY, "batch", batchId] });
  };
  const inState = (...s: IngestState[]) => r?.files.filter((f) => s.includes(f.state)) ?? [];
  return (
    <DropTarget onFiles={add} disabled={!allowed} className="mx-auto flex min-h-full max-w-5xl flex-col gap-6">
      {(over) => (
        <>
          {rep.isLoading && <LoadingBlock label="Loading import" />}
          {rep.error && <ErrorState title="Couldn't load this import" error={rep.error} onRetry={() => rep.refetch()} />}
          {r && (
            <>
              <PageHeader
                back={{ to: "/imports", label: "Imports" }}
                title={r.batch.label}
                actions={
                  allowed && (
                    <>
                      <IconButton label="Rename this import" icon={<Pencil size={14} aria-hidden="true" />} onClick={() => setRenaming(true)} />
                      <FilePicker onFiles={add}>{over ? "Drop to add" : "Add files"}</FilePicker>
                    </>
                  )
                }
              />
              {renaming && <RenameDialog open id={batchId} label={r.batch.label} onClose={() => setRenaming(false)} />}
              <Uploading importId={batchId} />
              {!r.checks.all_hold && (
                <Alert tone="danger" title="The stored results don't add up">
                  These totals can't be trusted until it is investigated:{" "}
                  {Object.entries(r.check_failures)
                    .map(([check, names]) => `${check.replace(/_/g, " ")} (${names.join(", ")})`)
                    .join("; ")}
                  .
                </Alert>
              )}
              {r.files.length === 0 && !uploading && <p className="rounded-lg border border-dashed border-border-strong bg-surface px-6 py-12 text-center text-sm text-fg-muted">No files yet. Drop them here or choose Add files.</p>}
              <Outcome r={r} />
              <NeedsYou files={inState("awaiting_mapping", "failed")} canAct={allowed} onLeaveOut={setLeaving} />
              <NoAnswers files={inState("unsupported", "rejected", "duplicate", "excluded")} skipped={r.files.flatMap((f) => f.archive?.skipped ?? [])} canAct={allowed} />
              <Imported files={inState("extracted")} canAct={allowed} settled={!uploading && inState(...ACTIVE).length === 0} />
              {r.files.length > 0 && <Details r={r} />}
              {can.manageAi(session) && (r.summary.files_by_state.extracted ?? 0) > 0 && <AiAccessLine kind="import_batch" id={batchId} title={r.batch.label} />}
              <LeaveOutDialog files={leaving} onClose={() => setLeaving([])} />
            </>
          )}
        </>
      )}
    </DropTarget>
  );
}

export function HistoryFilePage({ session }: { session: SessionInfo }) {
  const { documentId = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [leaving, setLeaving] = useState(false);
  const w = useQuery({
    queryKey: [...HISTORY_KEY, "file", documentId],
    queryFn: () => api<ImportResult & { same_layout_waiting?: number }>(`/api/history/files/${documentId}`),
    enabled: can.importHistory(session),
  });
  if (!can.importHistory(session)) return <PermissionDenied what="imports" />;
  const data = w.data;
  const file = data?.document as unknown as HistoryFile | undefined;
  const back = () => {
    void qc.invalidateQueries({ queryKey: HISTORY_KEY });
    navigate(-1);
  };
  const waiting = !!data && !!(data.proposal || data.template);
  const others = (data?.same_layout_waiting ?? 1) - 1;
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4">
      <div>
        <button type="button" onClick={() => navigate(-1)} className="-ml-1 mb-1 inline-flex items-center gap-0.5 rounded-sm text-xs text-fg-muted hover:text-fg">
          <ChevronRight size={14} aria-hidden="true" className="rotate-180" /> Back to the import
        </button>
        <PageHeader
          title={file ? `Choose columns for ${fileName(file)}` : "Choose columns"}
          description={
            waiting
              ? `${file?.waiting_for ? WAITING[file.waiting_for] : ""} Say which column holds the question and which hold the answer.${others > 0 ? ` ${plural(others, "other file")} with the same columns will follow.` : ""}`
              : undefined
          }
          actions={waiting && <Button onClick={() => setLeaving(true)}>Leave this file out</Button>}
        />
      </div>
      {w.isLoading && <LoadingBlock label="Loading file" />}
      {w.error && <ErrorState title="Couldn't load this file" error={w.error} onRetry={() => w.refetch()} />}
      {data && !waiting && (
        <Alert tone="info" title="Nothing to choose">
          This file is no longer waiting for you.
        </Alert>
      )}
      {waiting && <ConfirmStructure result={data} startFrom={data.state === "recognized" ? "template" : "proposal"} history={{ onDone: back }} />}
      <LeaveOutDialog files={leaving && file ? [file] : []} onClose={() => setLeaving(false)} onDone={back} />
    </div>
  );
}
