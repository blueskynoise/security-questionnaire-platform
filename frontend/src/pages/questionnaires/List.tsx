import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { FilePlus2, Upload } from "lucide-react";
import { useMemo, useRef, useState, type DragEvent, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { DataTable } from "../../components/domain/DataTable";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, EmptyState, PermissionDenied } from "../../components/ui/Feedback";
import { Field, Input } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { PageHeader } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, newIdempotencyKey, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDate } from "../../lib/format";
import { uploadImport, type ImportResult, type Questionnaire } from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { byUrgency, DueDate, Progress } from "./summary";

export const QUESTIONNAIRES_KEY = ["questionnaires"] as const;

/** Upload a customer's original file. The file is kept unchanged; nothing is created until its structure is confirmed. */
export function UploadZone({ onUploaded }: { onUploaded: (r: ImportResult) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const upload = useMutation({ mutationFn: uploadImport, onSuccess: onUploaded });
  const pick = (files: FileList | null) => {
    const f = files?.[0];
    if (f) upload.mutate(f);
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDrag(false);
    pick(e.dataTransfer.files);
  };
  return (
    <div className="flex flex-col gap-2">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={onDrop}
        className={cn(
          "flex flex-col items-center gap-2 rounded-lg border border-dashed px-6 py-10 text-center",
          drag ? "border-accent bg-accent-subtle" : "border-border-strong bg-surface",
        )}
      >
        <Upload size={22} aria-hidden="true" className="text-accent" />
        <p className="text-sm font-medium text-fg">Drop the customer's CSV file here, or</p>
        <Button variant="primary" onClick={() => input.current?.click()} loading={upload.isPending}>
          Choose file
        </Button>
        <input
          ref={input}
          type="file"
          accept=".csv,.tsv,.txt,text/csv"
          className="sr-only"
          aria-label="Questionnaire file"
          onChange={(e) => {
            pick(e.target.files);
            e.target.value = "";
          }}
        />
        <p className="text-xs text-fg-muted">CSV in UTF-8, UTF-16 or Windows-1252. The original is stored unchanged and used for export.</p>
      </div>
      {upload.error && (
        <Alert tone="danger" title="Upload failed">
          {upload.error.message} Nothing was imported.
        </Alert>
      )}
    </div>
  );
}

function NewManualDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [customer, setCustomer] = useState("");
  const [key] = useState(newIdempotencyKey);
  const create = useMutation({
    mutationFn: () =>
      api<Questionnaire>("/api/questionnaires", {
        method: "POST",
        body: { title: title.trim(), customer_name: customer.trim() || null },
        idempotencyKey: key,
      }),
    onSuccess: (q) => {
      void qc.invalidateQueries({ queryKey: QUESTIONNAIRES_KEY });
      navigate(`/questionnaires/${q.id}`);
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (title.trim()) create.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="New questionnaire without a file" description="For questions received by email or in a call. It can't be exported into a template.">
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Field label="Title" error={create.error instanceof ApiError ? create.error.message : null}>
          <Input value={title} onChange={(e) => setTitle(e.target.value)} required autoFocus />
        </Field>
        <Field label="Customer" hint="Optional.">
          <Input value={customer} onChange={(e) => setCustomer(e.target.value)} />
        </Field>
        <div className="mt-2 flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={!title.trim()}>
            Create
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function QuestionnairesPage({ session }: { session: SessionInfo }) {
  const navigate = useNavigate();
  const toast = useToast();
  const [manual, setManual] = useState(false);
  const [params, setParams] = useSearchParams();
  const importing = params.has("import");
  const setImporting = (on: boolean) => setParams(on ? { import: "1" } : {}, { replace: true });
  const list = useQuery({
    queryKey: QUESTIONNAIRES_KEY,
    queryFn: () => api<Questionnaire[]>("/api/questionnaires"),
    enabled: can.readQuestionnaires(session),
  });
  const manage = can.manageQuestionnaires(session);
  const rows = useMemo(() => list.data && [...list.data].sort(byUrgency), [list.data]);

  const columns = useMemo<ColumnDef<Questionnaire, unknown>[]>(
    () => [
      {
        header: "Questionnaire",
        accessorKey: "title",
        cell: ({ row }) => (
          <Link to={`/questionnaires/${row.original.id}`} className="font-medium text-fg hover:underline">
            {row.original.title}
          </Link>
        ),
      },
      { header: "Customer", id: "customer_name", accessorFn: (q) => q.customer_name ?? undefined, sortUndefined: "last", cell: ({ getValue }) => (getValue() as string) || <span className="text-fg-muted">—</span> },
      { header: "Progress", id: "progress", accessorFn: (q) => (q.progress.total ? q.progress.resolved / q.progress.total : 0), cell: ({ row }) => <Progress q={row.original} /> },
      { header: "Due", id: "due_at", accessorFn: (q) => q.due_at ?? undefined, sortUndefined: "last", cell: ({ row }) => <DueDate q={row.original} /> },
      { header: "ID", accessorKey: "display_id", cell: ({ getValue }) => <span className="whitespace-nowrap text-fg-muted tabular-nums">{getValue() as string}</span> },
      {
        header: "Status",
        accessorKey: "status",
        cell: ({ getValue }) => (getValue() === "completed" ? <Badge tone="success">Completed</Badge> : <Badge tone="neutral">Open</Badge>),
      },
      { header: "Created", accessorKey: "created_at", cell: ({ getValue }) => <span className="whitespace-nowrap text-fg-muted">{formatDate(getValue() as string)}</span> },
    ],
    [],
  );

  if (!can.readQuestionnaires(session)) return <PermissionDenied what="questionnaires" />;

  const onUploaded = (r: ImportResult) => {
    if (r.duplicate_of) toast("This exact file was uploaded before. Continuing with a new import.", "info");
    navigate(`/questionnaires/import/${r.document.id}`, { state: r });
  };

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-6">
      <PageHeader
        title="Questionnaires"
        description="Customer security questionnaires, the most urgent first."
        actions={
          manage && (
            <>
              <Button icon={<FilePlus2 size={15} aria-hidden="true" />} onClick={() => setManual(true)}>
                New without file
              </Button>
              <Button variant="primary" icon={<Upload size={15} aria-hidden="true" />} onClick={() => setImporting(!importing)} aria-expanded={importing}>
                Import file
              </Button>
            </>
          )
        }
      />
      {manage && (importing || (list.data && list.data.length === 0)) && <UploadZone onUploaded={onUploaded} />}
      <DataTable
        label="Questionnaires"
        data={rows}
        loading={list.isLoading}
        error={list.error}
        onRetry={() => list.refetch()}
        columns={columns}
        getRowId={(q) => q.id}
        viewsKey="sqp-views-questionnaires"
        onOpen={(q) => navigate(`/questionnaires/${q.id}`)}
        empty={
          <EmptyState
            title="No questionnaires yet"
            description={manage ? "Import the customer's file to start. Its layout is kept, so the export goes back in the same template." : "Nothing has been imported yet."}
          />
        }
      />
      {manage && <NewManualDialog open={manual} onOpenChange={setManual} />}
    </div>
  );
}
