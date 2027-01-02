import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileArchive, FileText, FileX2, Upload, X } from "lucide-react";
import { useRef, useState, type DragEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { GrantGate } from "../../components/GrantGate";
import { PastAnswersTabs } from "./PastAnswers";
import { Badge } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Field, Input } from "../../components/ui/Form";
import { Card, PageHeader, Segmented } from "../../components/ui/Page";
import type { SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatNumber, formatRelative, plural } from "../../lib/format";
import { HISTORY_KEY, historyApi, type Batch } from "../../lib/history";
import { formatBytes } from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { droppedFiles, kindOf, stage, suggestName, summarize, typeLabel, type Staged } from "../../lib/staging";
import { startUploads } from "../../lib/uploads";

export const ACCEPT = ".csv,.tsv,.txt,.zip,text/csv,application/zip";

/** Accepts files anywhere inside it. */
export function DropTarget({ onFiles, disabled, className, children }: { onFiles: (f: File[]) => void; disabled?: boolean; className?: string; children: (over: boolean) => ReactNode }) {
  const depth = useRef(0); // enter/leave also fire for every child
  const [over, setOver] = useState(false);
  const has = (e: DragEvent) => !disabled && Array.from(e.dataTransfer.types).includes("Files");
  return (
    <div
      className={className}
      onDragEnter={(e) => {
        if (!has(e)) return;
        depth.current++;
        setOver(true);
      }}
      onDragLeave={(e) => {
        if (!has(e)) return;
        depth.current = Math.max(0, depth.current - 1);
        if (!depth.current) setOver(false);
      }}
      onDragOver={(e) => has(e) && e.preventDefault()}
      onDrop={(e) => {
        if (!has(e)) return;
        e.preventDefault();
        depth.current = 0;
        setOver(false);
        void droppedFiles(e.dataTransfer).then((f) => f.length && onFiles(f));
      }}
    >
      {children(over)}
    </div>
  );
}

export function FilePicker({ onFiles, children, variant = "secondary", disabled }: { onFiles: (f: File[]) => void; children: ReactNode; variant?: "primary" | "secondary"; disabled?: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        accept={ACCEPT}
        className="sr-only"
        tabIndex={-1}
        aria-label="Files to import"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) onFiles(files);
        }}
      />
      <Button variant={variant} disabled={disabled} onClick={() => input.current?.click()}>
        {children}
      </Button>
    </>
  );
}

const ICON = { readable: FileText, archive: FileArchive, unreadable: FileX2 } as const;

function StagedFile({ s, onRemove }: { s: Staged; onRemove: () => void }) {
  const Icon = ICON[s.kind];
  const inside = s.entries ? summarize([s]) : null;
  return (
    <li className="px-5 py-2.5">
      <div className="flex items-center gap-3">
        <Icon size={16} aria-hidden="true" className={cn("shrink-0", s.kind === "unreadable" ? "text-warning" : "text-fg-muted")} />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm text-fg">{s.file.name}</div>
          {s.kind === "unreadable" && <div className="text-xs text-warning">{typeLabel(s.file.name)} files can't be read yet. Save it as CSV to import its answers.</div>}
          {s.kind === "archive" && !s.entries && <div className="text-xs text-fg-muted">Its contents are listed after the upload.</div>}
        </div>
        <span className="text-xs text-fg-muted tabular-nums">{formatBytes(s.file.size)}</span>
        <IconButton label={`Remove ${s.file.name}`} onClick={onRemove} icon={<X size={14} aria-hidden="true" />} />
      </div>
      {s.entries && inside && (
        <details className="mt-1 ml-7 text-xs">
          <summary className="cursor-pointer text-fg-muted hover:text-fg">
            {plural(s.entries.length, "file")} inside{inside.unreadable.length > 0 && `, ${inside.unreadable.map(([t, n]) => `${n} ${t}`).join(", ")} can't be read`}
          </summary>
          <ul className="mt-1.5 grid max-h-56 gap-x-6 gap-y-0.5 overflow-auto sm:grid-cols-2" tabIndex={0} aria-label={`Files inside ${s.file.name}`}>
            {s.entries.map((e) => (
              <li key={e.name} className={cn("truncate", kindOf(e.name, true) === "unreadable" ? "text-warning" : "text-fg-muted")} title={e.name}>
                {e.name}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

/** What will be imported, before an import exists. Nothing is stored until it is confirmed. */
function Staging({ items, onAdd, onChange, onDone }: { items: Staged[]; onAdd: (f: File[]) => void; onChange: (s: Staged[]) => void; onDone: () => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [name, setName] = useState<string | null>(null);
  const [who, setWho] = useState<"mixed" | "one">("mixed");
  const [customer, setCustomer] = useState("");
  const s = summarize(items);
  const suggested = suggestName(items);
  const create = useMutation({
    mutationFn: () => historyApi.createBatch({ label: name?.trim() || suggested, defaults: { customer_name: (who === "one" && customer.trim()) || null } }),
    onSuccess: (b) => {
      startUploads(b.id, items.map((i) => i.file));
      void qc.invalidateQueries({ queryKey: [...HISTORY_KEY, "batches"] });
      onDone();
      navigate(`/imports/${b.id}`);
    },
  });
  const cannot = s.unreadable.reduce((a, [, n]) => a + n, 0);
  const nothing = s.readable === 0 && s.unknownArchives === 0;
  return (
    <Card>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border px-5 py-4">
          <div>
            <h2 className="text-base font-semibold text-fg">
              {nothing ? "None of these files can be read" : s.readable ? `${plural(s.readable, "file")} ready to import` : "Ready to import"}
            </h2>
            <p className="mt-0.5 text-sm text-fg-muted">
              {cannot > 0
                ? `${plural(cannot, "file")} can't be read yet (${s.unreadable.map(([t, n]) => `${n} ${t}`).join(", ")}). ${cannot === 1 ? "It is" : "They are"} still listed in the import, so nothing goes missing.`
                : "Nothing has been uploaded yet."}
            </p>
          </div>
          <FilePicker onFiles={onAdd}>Add more files</FilePicker>
        </div>
        <ul aria-label="Files to import" className="max-h-80 divide-y divide-border overflow-auto" tabIndex={0}>
          {items.map((i) => (
            <StagedFile key={i.key} s={i} onRemove={() => onChange(items.filter((x) => x !== i))} />
          ))}
        </ul>
        <div className="grid gap-5 border-t border-border px-5 py-4 md:grid-cols-2">
          <Field label="Name">
            <Input value={name ?? suggested} onChange={(e) => setName(e.target.value)} onFocus={(e) => e.target.select()} maxLength={300} />
          </Field>
          <div className="flex flex-col gap-1.5">
            <span className="text-sm font-medium text-fg">Who sent these?</span>
            <div className="flex flex-wrap items-center gap-2">
              <Segmented
                label="Who sent these?"
                name="who"
                value={who}
                onChange={setWho}
                options={[
                  { value: "mixed", label: "Several customers, or not sure" },
                  { value: "one", label: "One customer" },
                ]}
              />
              {who === "one" && <Input className="min-w-44 flex-1" aria-label="Customer" placeholder="Customer name" value={customer} onChange={(e) => setCustomer(e.target.value)} maxLength={300} autoFocus />}
            </div>
            {who === "mixed" && <span className="text-xs text-fg-muted">You can name the customer of each questionnaire after the import.</span>}
          </div>
        </div>
        {create.error && (
          <div className="px-5 pb-4">
            <ErrorState title="Couldn't start the import" error={create.error} saved="nothing" />
          </div>
        )}
        <div className="flex justify-end gap-2 border-t border-border px-5 py-4">
          <Button onClick={onDone}>Cancel</Button>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={nothing || (who === "one" && !customer.trim())}>
            {s.readable ? `Import ${plural(s.readable, "file")}` : "Import"}
          </Button>
        </div>
      </form>
    </Card>
  );
}

function ImportRow({ b }: { b: Batch }) {
  const files = Object.values(b.file_states).reduce((a, n) => a + (n ?? 0), 0);
  return (
    <li>
      <Link to={`/imports/${b.id}`} className="grid items-center gap-x-6 gap-y-1 px-5 py-3.5 -outline-offset-2 hover:bg-surface-sunken sm:grid-cols-[minmax(0,1fr)_auto_7rem]">
        <span className="min-w-0">
          <span className="block truncate font-medium text-fg">{b.label}</span>
          <span className="text-xs text-fg-muted">
            {b.answers ? `${plural(b.answers, "answer")} from ${plural(b.questionnaires ?? 0, "questionnaire")}` : files ? "No answers yet" : "No files yet"}
          </span>
        </span>
        <span>
          {b.status === "processing" ? (
            <Badge tone="info">Reading files</Badge>
          ) : b.attention > 0 ? (
            <Badge tone="warning">{b.attention === 1 ? "1 file needs you" : `${formatNumber(b.attention)} files need you`}</Badge>
          ) : null}
        </span>
        <span className="text-xs whitespace-nowrap text-fg-muted sm:text-right">{formatRelative(b.created_at)}</span>
      </Link>
    </li>
  );
}

export function HistoryImportsPage({ session }: { session: SessionInfo }) {
  const [staged, setStaged] = useState<Staged[]>([]);
  const allowed = can.importHistory(session);
  const batches = useQuery({
    queryKey: [...HISTORY_KEY, "batches"],
    queryFn: historyApi.batches,
    enabled: can.readHistory(session),
    refetchInterval: (q) => ((q.state.data as Batch[] | undefined)?.some((b) => b.status === "processing") ? 2000 : false),
  });
  if (!can.readHistory(session)) return <GrantGate grant="curation_access" session={session} />;
  const add = (files: File[]) =>
    void stage(files).then((more) => setStaged((now) => [...now, ...more.filter((m) => !now.some((n) => n.key === m.key))]));
  const list = batches.data ?? [];
  return (
    <DropTarget onFiles={add} disabled={!allowed} className="mx-auto flex min-h-full max-w-5xl flex-col gap-6">
      {(over) => (
        <>
          <PageHeader title="Past answers" description="Bring in questionnaires you have already answered. Their answers become searchable at once, and the recurring ones can become your answer library." />
          <PastAnswersTabs />
          {allowed && staged.length === 0 && (
            <div className={cn("flex flex-col items-center gap-3 rounded-lg border border-dashed px-6 text-center", list.length ? "py-8" : "py-16", over ? "border-accent bg-accent-subtle" : "border-border-strong bg-surface")}>
              <Upload size={22} aria-hidden="true" className="text-accent" />
              <div>
                <p className="text-sm font-medium text-fg">{over ? "Drop to add these files" : "Drop past questionnaires anywhere on this page"}</p>
                <p className="mt-0.5 text-xs text-fg-muted">CSV files, folders, or a ZIP with years of them. You see what is inside before anything is stored.</p>
              </div>
              <FilePicker onFiles={add} variant="primary">
                Choose files
              </FilePicker>
            </div>
          )}
          {allowed && staged.length > 0 && (
            <div className={cn("rounded-lg", over && "outline-2 outline-offset-4 outline-accent outline-dashed")}>
              <Staging items={staged} onAdd={add} onChange={setStaged} onDone={() => setStaged([])} />
            </div>
          )}
          {batches.isLoading && <LoadingBlock label="Loading imports" />}
          {batches.error && <ErrorState title="Couldn't load imports" error={batches.error} onRetry={() => batches.refetch()} />}
          {list.length > 0 && (
            <section aria-labelledby="earlier-h" className="flex flex-col gap-3">
              <h2 id="earlier-h" className="text-sm font-semibold text-fg">
                Earlier imports
              </h2>
              <ul className="divide-y divide-border overflow-hidden rounded-lg border border-border bg-surface shadow-card">
                {list.map((b) => (
                  <ImportRow key={b.id} b={b} />
                ))}
              </ul>
            </section>
          )}
          {batches.data && list.length === 0 && !allowed && <p className="text-sm text-fg-muted">Nothing has been imported yet.</p>}
        </>
      )}
    </DropTarget>
  );
}
