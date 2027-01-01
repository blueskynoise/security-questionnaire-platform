import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronLeft, FileArchive, RotateCcw, Upload } from "lucide-react";
import { useRef, useState, type DragEvent, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { MetricTile } from "../../components/domain/Evidence";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, EmptyState, ErrorState, LoadingBlock, PermissionDenied } from "../../components/ui/Feedback";
import { Field, Input } from "../../components/ui/Form";
import { PageHeader } from "../../components/ui/Page";
import { api, type SessionInfo } from "../../lib/api";
import { formatDateTime, formatNumber, plural } from "../../lib/format";
import {
  HISTORY_KEY,
  historyApi,
  META_SOURCE,
  STATE_LABELS,
  uploadHistoryFile,
  type HistoryFile,
  type IngestState,
  type Reconciliation,
} from "../../lib/history";
import type { ImportResult } from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { ConfirmStructure } from "../questionnaires/Import";

const canImport = can.importHistory;
const canRead = can.readHistory;
const ACTIVE: IngestState[] = ["queued", "processing"];

function StateBadge({ state }: { state: IngestState }) {
  const s = STATE_LABELS[state];
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

function NewBatch({ onCreated }: { onCreated: (id: string) => void }) {
  const [label, setLabel] = useState("");
  const [customer, setCustomer] = useState("");
  const create = useMutation({
    mutationFn: () => historyApi.createBatch({ label, defaults: { customer_name: customer.trim() || null } }),
    onSuccess: (b) => onCreated(b.id),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };
  return (
    <form onSubmit={submit} className="grid items-start gap-4 rounded-lg border border-border bg-surface p-5 shadow-card sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]">
      <Field label="Name of this import">
        <Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. 2024–2025 questionnaires" maxLength={300} />
      </Field>
      <Field label="Customer for every file (optional)" hint="Leave empty when files are from different customers. Unknown stays unknown.">
        <Input value={customer} onChange={(e) => setCustomer(e.target.value)} maxLength={300} />
      </Field>
      <Button type="submit" variant="primary" loading={create.isPending} className="sm:mt-7">
        Start an import
      </Button>
      {create.error && (
        <div className="sm:col-span-3">
          <ErrorState title="Couldn't start the import" error={create.error} saved="nothing" />
        </div>
      )}
    </form>
  );
}

export function HistoryImportsPage({ session }: { session: SessionInfo }) {
  const navigate = useNavigate();
  const batches = useQuery({ queryKey: [...HISTORY_KEY, "batches"], queryFn: historyApi.batches, enabled: canRead(session) });
  if (!canRead(session)) return <PermissionDenied what="historical imports" />;
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader title="Historical imports" description="Past questionnaires become searchable history. Nothing imported here is treated as verified, approved or usable for drafting." />
      {canImport(session) && <NewBatch onCreated={(id) => navigate(`/imports/${id}`)} />}
      {batches.isLoading && <LoadingBlock label="Loading imports" />}
      {batches.error && <ErrorState title="Couldn't load imports" error={batches.error} onRetry={() => batches.refetch()} />}
      {batches.data && batches.data.length === 0 && (
        <EmptyState title="No historical imports yet" description="Start an import, then add CSV files or ZIP archives of past questionnaires." icon={<FileArchive size={22} />} />
      )}
      {batches.data && batches.data.length > 0 && (
        <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface shadow-card">
          {batches.data.map((b) => {
            const total = Object.values(b.file_states).reduce((a, n) => a + (n ?? 0), 0);
            return (
              <li key={b.id}>
                <Link to={`/imports/${b.id}`} className="flex flex-wrap items-center gap-3 px-5 py-3.5 -outline-offset-2 hover:bg-surface-sunken">
                  <span className="font-medium text-fg">{b.label}</span>
                  <span className="text-xs text-fg-muted">{b.display_id}</span>
                  <BatchStatus status={b.status} />
                  <span className="ml-auto text-xs text-fg-muted">
                    {plural(total, "file")} · {formatDateTime(b.created_at)}
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function BatchStatus({ status }: { status: string }) {
  const m: Record<string, [string, "neutral" | "info" | "success" | "warning"]> = {
    open: ["No files yet", "neutral"],
    processing: ["Processing", "info"],
    completed: ["Complete", "success"],
    completed_with_issues: ["Complete, with files to resolve", "warning"],
  };
  const [label, tone] = m[status] ?? [status, "neutral"];
  return <Badge tone={tone}>{label}</Badge>;
}

function Dropzone({ batchId, onDone }: { batchId: string; onDone: () => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [progress, setProgress] = useState<{ done: number; total: number; errors: string[] } | null>(null);
  const [over, setOver] = useState(false);
  const send = async (files: File[]) => {
    if (!files.length) return;
    const errors: string[] = [];
    setProgress({ done: 0, total: files.length, errors });
    for (let i = 0; i < files.length; i++) {
      try {
        await uploadHistoryFile(batchId, files[i]!);
      } catch (e) {
        errors.push(`${files[i]!.name}: ${(e as Error).message}`);
      }
      setProgress({ done: i + 1, total: files.length, errors: [...errors] });
    }
    onDone();
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    void send(Array.from(e.dataTransfer.files));
  };
  const busy = progress !== null && progress.done < progress.total;
  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={drop}
      className={`flex flex-col items-center gap-2 rounded-lg border border-dashed p-8 text-center ${over ? "border-accent bg-accent-subtle" : "border-border-strong bg-surface"}`}
    >
      <Upload size={22} aria-hidden="true" className="text-accent" />
      <p className="text-sm font-medium text-fg">Drop CSV files or ZIP archives here, or</p>
      <input
        ref={input}
        type="file"
        multiple
        accept=".csv,.tsv,.txt,.zip,text/csv,application/zip"
        className="sr-only"
        aria-label="Choose files to import"
        onChange={(e) => {
          void send(Array.from(e.target.files ?? []));
          e.target.value = "";
        }}
      />
      <Button onClick={() => input.current?.click()} disabled={busy}>
        Choose files
      </Button>
      <p className="text-xs text-fg-muted">Every file is kept unchanged. Other formats are recorded as unsupported, never silently skipped.</p>
      {progress && (
        <p className="text-sm text-fg" aria-live="polite">
          Uploaded {progress.done} of {progress.total}
          {progress.errors.length > 0 && `, ${progress.errors.length} refused`}
        </p>
      )}
      {progress && progress.errors.length > 0 && (
        <Alert tone="danger" title="Some uploads were refused">
          <ul className="list-disc pl-4 text-left">
            {progress.errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </Alert>
      )}
    </div>
  );
}

function fileLabel(f: HistoryFile) {
  return f.entry_name ?? f.filename ?? f.id;
}

function FileRow({ f, all, canAct, onRetry }: { f: HistoryFile; all: HistoryFile[]; canAct: boolean; onRetry: (id: string) => void }) {
  const dupOf = f.duplicate_of ? all.find((x) => x.id === f.duplicate_of) : null;
  const parent = f.parent_document_id ? all.find((x) => x.id === f.parent_document_id) : null;
  return (
    <tr className="border-t border-border align-top">
      <th scope="row" className="max-w-72 px-4 py-2.5 text-left font-medium text-fg">
        <div className="truncate" title={fileLabel(f)}>
          {fileLabel(f)}
        </div>
        {parent && <div className="text-xs font-normal text-fg-muted">in {parent.filename}</div>}
      </th>
      <td className="px-4 py-2.5">
        <StateBadge state={f.state} />
      </td>
      <td className="px-4 py-2.5 text-sm text-fg-muted">
        {f.state === "extracted" && (
          <span>
            {f.answers} answer{f.answers === 1 ? "" : "s"} · {f.questions} question{f.questions === 1 ? "" : "s"}
            {f.unanswered_questions > 0 && ` (${f.unanswered_questions} unanswered)`}
            {f.structure_source === "automatic" && <div className="text-xs">Columns recognized automatically</div>}
          </span>
        )}
        {f.state === "duplicate" && <span>Same bytes as {dupOf ? fileLabel(dupOf) : "an earlier upload"}; counted once</span>}
        {f.state === "expanded" && f.archive && (
          <span>
            {f.archive.entries} file{f.archive.entries === 1 ? "" : "s"} taken out
            {f.archive.skipped.length > 0 && `, ${f.archive.skipped.length} skipped (${[...new Set(f.archive.skipped.map((s) => s.reason.replace(/_/g, " ")))].join(", ")})`}
          </span>
        )}
        {f.error?.message && (
          <span>
            {f.error.message}
            {f.error.line ? ` (line ${f.error.line})` : ""}
          </span>
        )}
        {f.state === "awaiting_mapping" && <span>Columns not recognized with confidence. Confirm this layout once; files with the same columns follow.</span>}
        {f.relations
          .filter((r) => r.role === "newer")
          .map((r) => (
            <div key={r.of} className="text-xs">
              {r.kind === "copy" ? "Copy" : "Revision"} of {r.of}; recurrence counts the family once
            </div>
          ))}
      </td>
      <td className="px-4 py-2.5 text-xs text-fg-muted">
        {Object.entries(f.metadata).length === 0 ? (
          <span>Unknown</span>
        ) : (
          Object.entries(f.metadata).map(([k, v]) => (
            <div key={k}>
              {k === "answered_on" ? "Date" : k === "customer_name" ? "Customer" : k}: <span className="text-fg">{v.value}</span> ({META_SOURCE[v.source] ?? v.source})
            </div>
          ))
        )}
      </td>
      <td className="px-4 py-2.5 text-right">
        {f.questionnaire && <span className="font-mono text-xs text-fg-muted">{f.questionnaire.display_id}</span>}
        {canAct && f.state === "awaiting_mapping" && (
          <Link to={`/imports/files/${f.id}`} className="text-sm font-medium text-accent underline">
            Confirm structure
          </Link>
        )}
        {canAct && f.state === "failed" && (
          <Button size="sm" icon={<RotateCcw size={12} aria-hidden="true" />} onClick={() => onRetry(f.id)}>
            Retry
          </Button>
        )}
      </td>
    </tr>
  );
}

function Summary({ r }: { r: Reconciliation }) {
  const s = r.summary;
  const st = s.files_by_state;
  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
      <MetricTile label="Files" value={s.files} definition="Every uploaded file and every file taken out of an archive. Each is in exactly one state below." />
      <MetricTile label="Imported files" value={st.extracted ?? 0} definition="Files whose answers were extracted into history." />
      <MetricTile label="Historical answers" value={s.historical_answers} definition="Non-empty answers extracted, each with a HIST ID and its original wording and location." />
      <MetricTile
        label="Files to resolve"
        value={(st.awaiting_mapping ?? 0) + (st.failed ?? 0) + (st.queued ?? 0) + (st.processing ?? 0)}
        definition="Files waiting for a structure confirmation, still processing, or failed. Ingestion is complete only when this is zero."
      />
    </div>
  );
}

export function HistoryBatchPage({ session }: { session: SessionInfo }) {
  const { batchId = "" } = useParams();
  const qc = useQueryClient();
  const key = [...HISTORY_KEY, "batch", batchId];
  const rep = useQuery({
    queryKey: key,
    queryFn: () => historyApi.batch(batchId),
    enabled: canRead(session),
    refetchInterval: (q) => {
      const d = q.state.data as Reconciliation | undefined;
      return d && d.files.some((f) => ACTIVE.includes(f.state)) ? 1500 : false;
    },
  });
  const retry = useMutation({ mutationFn: historyApi.retry, onSuccess: () => qc.invalidateQueries({ queryKey: key }) });
  if (!canRead(session)) return <PermissionDenied what="historical imports" />;
  const r = rep.data;
  const s = r?.summary;
  const active = r ? r.files.filter((f) => ACTIVE.includes(f.state)).length : 0;
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      {rep.isLoading && <LoadingBlock label="Loading import" />}
      {rep.error && <ErrorState title="Couldn't load this import" error={rep.error} onRetry={() => rep.refetch()} />}
      {r && s && (
        <>
          <PageHeader
            back={{ to: "/imports", label: "Historical imports" }}
            title={r.batch.label}
            description={
              <span className="flex items-center gap-2">
                {r.batch.display_id} <BatchStatus status={r.batch.status} />
              </span>
            }
          />
          {canImport(session) && <Dropzone batchId={batchId} onDone={() => qc.invalidateQueries({ queryKey: key })} />}
          {s.files > 0 && <Summary r={r} />}
          {active > 0 && (
            <p className="text-sm text-fg-muted" aria-live="polite">
              Processing {active} file{active === 1 ? "" : "s"}…
            </p>
          )}
          {s.files > 0 && (
            <section aria-labelledby="recon-h" className="flex flex-col gap-4">
              <h2 id="recon-h" className="text-base font-semibold text-fg">
                Reconciliation
              </h2>
              {r.ingestion_complete ? (
                (s.files_by_state.failed ?? 0) + (s.files_by_state.awaiting_mapping ?? 0) === 0 ? (
                  <Alert tone="success" title="Every file is accounted for">
                    {formatNumber(s.historical_answers)} answers from {s.files_by_state.extracted ?? 0} files are in history. Duplicates, unsupported files and skipped archive entries are listed below with their reasons.
                  </Alert>
                ) : (
                  <Alert tone="warning" title="Some files still need you">Confirm the structure of waiting files, or retry failed ones.</Alert>
                )
              ) : (
                <Alert tone="info" title="Ingestion is not complete yet">
                  {r.checks.unresolved_files} file{r.checks.unresolved_files === 1 ? " is" : "s are"} still queued, processing or waiting for a structure confirmation. Uploading a file is not the same as importing it.
                </Alert>
              )}
              {!r.checks.all_hold && (
                <Alert tone="danger" title="The stored results do not reconcile">
                  Some files are recorded inconsistently, so these totals cannot be trusted until it is investigated:{" "}
                  {Object.entries(r.check_failures)
                    .map(([check, names]) => `${check.replace(/_/g, " ")} (${names.join(", ")})`)
                    .join("; ")}
                  .
                </Alert>
              )}
              <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
                {(
                  [
                    ["Rows in imported files", s.records],
                    ["Question rows", s.question_records],
                    ["Other rows (headers, sections, blanks)", s.other_records],
                    ["Rows that failed", s.failed_records],
                    ["Questions", s.questions],
                    ["Unanswered questions", s.unanswered_questions],
                    ["Archive entries skipped", s.archive_entries_skipped],
                    ["Copies or revisions", s.copies_or_revisions],
                  ] as [string, number][]
                ).map(([label, n]) => (
                  <div key={label} className="flex justify-between gap-2 border-b border-border py-2">
                    <dt className="text-fg-muted">{label}</dt>
                    <dd className="font-medium text-fg tabular-nums">{formatNumber(n)}</dd>
                  </div>
                ))}
              </dl>
              <div className="overflow-x-auto rounded-lg border border-border bg-surface shadow-card">
                <table className="w-full text-sm">
                  <caption className="sr-only">Files in this import</caption>
                  <thead className="text-left text-xs text-fg-muted">
                    <tr>
                      <th scope="col" className="px-4 py-2.5 font-medium">File</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">State</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">Outcome</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">Context</th>
                      <th scope="col" className="px-4 py-2.5 font-medium">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {r.files.map((f) => (
                      <FileRow key={f.id} f={f} all={r.files} canAct={canImport(session)} onRetry={(id) => retry.mutate(id)} />
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
          {r.ingestion_complete && (s.files_by_state.extracted ?? 0) > 0 && (
            <p className="text-sm">
              <Link to="/review?tab=runs" className="font-medium text-accent underline">
                Group the history into candidates
              </Link>{" "}
              <span className="text-fg-muted">(a normalization run proposes a small set of reusable statements for review).</span>
            </p>
          )}
        </>
      )}
    </div>
  );
}

export function HistoryFilePage({ session }: { session: SessionInfo }) {
  const { documentId = "" } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const w = useQuery({
    queryKey: [...HISTORY_KEY, "file", documentId],
    queryFn: () => api<ImportResult & { same_layout_waiting?: number }>(`/api/history/files/${documentId}`),
    enabled: canImport(session),
  });
  if (!canImport(session)) return <PermissionDenied what="historical imports" />;
  const data = w.data;
  const back = () => {
    void qc.invalidateQueries({ queryKey: HISTORY_KEY });
    navigate(-1);
  };
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-4">
      <div>
        <button type="button" onClick={() => navigate(-1)} className="-ml-1 mb-1 inline-flex items-center gap-0.5 rounded-sm text-xs text-fg-muted hover:text-fg">
          <ChevronLeft size={14} aria-hidden="true" /> Back to the import
        </button>
        <PageHeader title={`Confirm the structure of ${(data?.document as unknown as HistoryFile | undefined)?.entry_name ?? data?.document?.filename ?? "this file"}`} />
      </div>
      {w.isLoading && <LoadingBlock label="Loading file" />}
      {w.error && <ErrorState title="Couldn't load this file" error={w.error} onRetry={() => w.refetch()} />}
      {data && !data.proposal && !data.template && (
        <Alert tone="info" title="Nothing to confirm">
          This file is no longer waiting for a structure confirmation.
        </Alert>
      )}
      {data && (data.proposal || data.template) && (
        <>
          <Alert tone="info" title="Historical import">
            Say which column holds the question and which hold the answer: a short choice (Yes / No / N/A), a written explanation, or both. Nothing is ever written back to historical files.
            {data.same_layout_waiting && data.same_layout_waiting > 1
              ? ` ${data.same_layout_waiting - 1} other waiting file${data.same_layout_waiting > 2 ? "s have" : " has"} the same columns and will be imported with this structure.`
              : ""}
          </Alert>
          <ConfirmStructure result={data} startFrom={data.state === "recognized" ? "template" : "proposal"} history={{ onDone: back }} />
        </>
      )}
    </div>
  );
}
