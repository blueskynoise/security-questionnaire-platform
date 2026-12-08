import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, FileWarning } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock, PermissionDenied } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Select } from "../../components/ui/Form";
import { api, newIdempotencyKey, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import {
  DELIMITERS,
  ENCODINGS,
  NEED_LABELS,
  ROLE_HELP,
  ROLE_OPTIONS,
  WRITABLE_ROLES,
  formatBytes,
  type ColumnConstraint,
  type ColumnProposal,
  type ImportResult,
  type Mapping,
  type PreviewRecord,
  type PreviewResult,
  type Role,
} from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { HISTORY_KEY } from "../../lib/history";
import { QUESTIONNAIRES_KEY } from "./List";

interface Details {
  title: string;
  customer_name: string;
  due_at: string;
  template_label: string;
}

function DetailsFields({ value, onChange, showTemplate }: { value: Details; onChange: (d: Details) => void; showTemplate: boolean }) {
  return (
    <fieldset className="grid gap-3 sm:grid-cols-2">
      <legend className="mb-2 text-sm font-medium text-fg">Details (all optional)</legend>
      <Field label="Title" hint="Defaults to the file name.">
        <Input value={value.title} onChange={(e) => onChange({ ...value, title: e.target.value })} />
      </Field>
      <Field label="Customer">
        <Input value={value.customer_name} onChange={(e) => onChange({ ...value, customer_name: e.target.value })} />
      </Field>
      <Field label="Due date">
        <Input type="date" value={value.due_at} onChange={(e) => onChange({ ...value, due_at: e.target.value })} />
      </Field>
      {showTemplate && (
        <Field label="Template name" hint="How this layout is listed when the next file arrives.">
          <Input value={value.template_label} onChange={(e) => onChange({ ...value, template_label: e.target.value })} />
        </Field>
      )}
    </fieldset>
  );
}

function detailsBody(d: Details) {
  return {
    title: d.title.trim() || null,
    customer_name: d.customer_name.trim() || null,
    due_at: d.due_at ? new Date(`${d.due_at}T00:00:00`).toISOString() : null,
    template_label: d.template_label.trim() || null,
  };
}

function useConfirm(documentId: string) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [key] = useState(newIdempotencyKey);
  return useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api<{ questionnaire_id: string; display_id: string; questions: number }>(`/api/imports/${documentId}/confirm`, {
        method: "POST",
        body,
        idempotencyKey: key,
      }),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: QUESTIONNAIRES_KEY });
      navigate(`/questionnaires/${r.questionnaire_id}`, { replace: true });
    },
  });
}

function useHistoryConfirm(documentId: string, onDone?: (r: unknown) => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => api<unknown>(`/api/history/files/${documentId}/confirm`, { method: "POST", body }),
    // A confirmation re-queues every waiting file with the same layout: cached batch views are stale.
    onSuccess: async (r) => {
      await qc.invalidateQueries({ queryKey: HISTORY_KEY, refetchType: "all" });
      onDone?.(r);
    },
  });
}

function Counts({ counts, questions, prefilled }: { counts?: Record<string, number>; questions?: number; prefilled?: number }) {
  if (!counts) return null;
  const items: [string, number | undefined][] = [
    ["Questions", questions],
    ["Already answered in the file", prefilled],
    ["Section headings", counts.section],
    ["Instructions", counts.instruction],
    ["Blank rows", counts.blank],
    ["Other rows kept as-is", counts.unknown],
  ];
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-3" aria-live="polite">
      {items
        .filter(([, n]) => n !== undefined)
        .map(([label, n]) => (
          <div key={label} className="flex justify-between gap-2 border-b border-border py-1">
            <dt className="text-fg-muted">{label}</dt>
            <dd className="font-medium text-fg tabular-nums">{n ?? 0}</dd>
          </div>
        ))}
    </dl>
  );
}

function Recognized({ result, onReview }: { result: ImportResult; onReview: () => void }) {
  const confirm = useConfirm(result.document.id);
  const [details, setDetails] = useState<Details>({ title: "", customer_name: "", due_at: "", template_label: "" });
  const t = result.template!;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    confirm.mutate(detailsBody(details));
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-5">
      <Alert tone="success" title={`Recognized: ${t.label}`}>
        Same layout as before. Using the approved structure (version {t.version}); nothing to confirm.
      </Alert>
      <Counts counts={result.counts} questions={result.questions} prefilled={result.prefilled} />
      {(result.warnings ?? []).length > 0 && (
        <Alert tone="warning" title="Notes about this file">
          <ul className="list-disc pl-4">
            {result.warnings!.map((w, i) => (
              <li key={i}>{w.message}</li>
            ))}
          </ul>
        </Alert>
      )}
      <DetailsFields value={details} onChange={setDetails} showTemplate={false} />
      {confirm.error && <ErrorState title="Couldn't create the questionnaire" error={confirm.error} saved="nothing" />}
      <div className="flex justify-between gap-2">
        <Button variant="ghost" onClick={onReview}>
          Review structure anyway
        </Button>
        <Button type="submit" variant="primary" loading={confirm.isPending}>
          Create questionnaire
        </Button>
      </div>
    </form>
  );
}

function confidenceLabel(c: number | undefined): { text: string; tone: "success" | "warning" | "neutral" } {
  if (c === undefined) return { text: "—", tone: "neutral" };
  if (c >= 0.8) return { text: `High (${Math.round(c * 100)}%)`, tone: "success" };
  if (c >= 0.5) return { text: `Medium (${Math.round(c * 100)}%)`, tone: "warning" };
  return { text: `Low (${Math.round(c * 100)}%)`, tone: "warning" };
}

const BASIS: Record<string, string> = {
  name: "Matched by column name",
  position: "Matched by position",
  proposal: "New proposal",
  approved: "Approved mapping",
};

function splitValues(s: string): string[] {
  return s
    .split(/[\n,;|]/)
    .map((x) => x.trim())
    .filter(Boolean);
}

function ConstraintEditor({
  role,
  value,
  hints,
  onChange,
  label,
}: {
  role: Role;
  value: ColumnConstraint;
  hints: string[];
  onChange: (c: ColumnConstraint) => void;
  label: string;
}) {
  const [allowed, setAllowed] = useState((value.allowed_values ?? []).join(", "));
  useEffect(() => setAllowed((value.allowed_values ?? []).join(", ")), [value.allowed_values]);
  return (
    <div className="flex flex-col gap-2">
      {role === "response" && (
        <>
          <Field label={`Allowed values for ${label}`} hint="Comma-separated. Leave empty for free text.">
            <Input
              value={allowed}
              onChange={(e) => setAllowed(e.target.value)}
              onBlur={() => {
                const vals = splitValues(allowed);
                onChange({ ...value, allowed_values: vals.length ? vals : null });
              }}
              placeholder="Yes, No, N/A"
            />
          </Field>
          {hints.length > 0 && !(value.allowed_values ?? []).length && (
            <p className="text-xs text-fg-muted">
              Seen in the file: {hints.slice(0, 6).join(", ")}{" "}
              <button type="button" className="font-medium text-accent underline" onClick={() => onChange({ ...value, allowed_values: hints })}>
                Use these
              </button>
            </p>
          )}
          {(value.allowed_values ?? []).length > 0 && (
            <Checkbox
              label="Ignore letter case"
              checked={value.match === "case_insensitive"}
              onChange={(e) => onChange({ ...value, match: e.target.checked ? "case_insensitive" : "exact" })}
            />
          )}
        </>
      )}
      <Field label={`Maximum length for ${label}`} hint="Optional.">
        <Input
          type="number"
          min={1}
          value={value.max_length ?? ""}
          onChange={(e) => onChange({ ...value, max_length: e.target.value ? Math.max(1, Number(e.target.value)) : null })}
          className="w-32"
        />
      </Field>
    </div>
  );
}

function cleanConstraints(c: Record<string, ColumnConstraint>): Record<string, ColumnConstraint> {
  const out: Record<string, ColumnConstraint> = {};
  for (const [k, v] of Object.entries(c)) {
    const cfg: ColumnConstraint = {};
    if (v.allowed_values?.length) {
      cfg.allowed_values = v.allowed_values;
      if (v.match === "case_insensitive") cfg.match = "case_insensitive";
    }
    if (v.max_length) cfg.max_length = v.max_length;
    if (Object.keys(cfg).length) out[k] = cfg;
  }
  return out;
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

const KIND_LABEL: Record<string, string> = {
  header: "Header",
  question: "Question",
  section: "Section",
  instruction: "Instruction",
  blank: "Blank",
  unknown: "Kept as-is",
  preamble: "Before header",
};

function RecordsPreview({ records, headerRow, width }: { records: PreviewRecord[]; headerRow: number; width: number }) {
  return (
    <div className="max-h-80 overflow-auto rounded-md border border-border">
      <table className="w-full text-xs">
        <caption className="sr-only">First rows of the file and how each is read</caption>
        <thead className="sticky top-0 bg-surface-sunken">
          <tr>
            <th scope="col" className="px-2 py-1 text-left font-medium text-fg-muted">Row</th>
            <th scope="col" className="px-2 py-1 text-left font-medium text-fg-muted">Read as</th>
            {Array.from({ length: width }, (_, i) => (
              <th key={i} scope="col" className="px-2 py-1 text-left font-medium text-fg-muted">
                {String.fromCharCode(65 + (i % 26))}
                {i >= 26 ? Math.floor(i / 26) : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {records.map((r) => {
            const kind = r.ordinal === headerRow ? "header" : r.ordinal < headerRow ? "preamble" : (r.kind ?? "");
            return (
              <tr key={r.ordinal} className={cn("border-t border-border", r.ordinal === headerRow && "bg-accent-subtle font-medium")}>
                <td className="px-2 py-1 text-fg-muted tabular-nums">{r.ordinal + 1}</td>
                <td className="px-2 py-1 whitespace-nowrap text-fg-muted">{KIND_LABEL[kind] ?? kind}</td>
                {Array.from({ length: width }, (_, i) => (
                  <td key={i} className="max-w-48 truncate px-2 py-1 text-fg" title={r.values[i]}>
                    {r.values[i] ?? ""}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Confirm structure. With `history`, the same screen confirms a historical layout: nothing is ever
 * written back to historical files, so write authorization and live details are not asked for. */
export function ConfirmStructure({
  result,
  startFrom,
  history,
}: {
  result: ImportResult;
  startFrom: "proposal" | "template";
  history?: { onDone: (r: unknown) => void };
}) {
  const id = result.document.id;
  const liveConfirm = useConfirm(id);
  const historyConfirm = useHistoryConfirm(id, history?.onDone);
  const confirm = history ? historyConfirm : liveConfirm;
  const base = history ? `/api/history/files/${id}` : `/api/imports/${id}`;
  const initial: Mapping =
    startFrom === "template" && result.template
      ? result.template.mapping
      : (result.suggestion ?? result.proposal?.mapping ?? { header_row: 0, roles: [], write_authorized: [], constraints: {} });
  const [mapping, setMapping] = useState<Mapping>({
    header_row: initial.header_row,
    roles: [...initial.roles],
    write_authorized: [...(initial.write_authorized ?? [])],
    constraints: { ...(initial.constraints ?? {}) },
  });
  const [header, setHeader] = useState<string[]>(result.proposal?.header ?? []);
  const [columns, setColumns] = useState<ColumnProposal[]>(result.proposal?.columns ?? []);
  const [basis, setBasis] = useState<string[] | undefined>(result.suggestion?.basis);
  const [encoding, setEncoding] = useState<string>(String(result.detection?.profile?.encoding ?? ""));
  const [delimiter, setDelimiter] = useState<string>(String(result.detection?.profile?.delimiter ?? ""));
  const [readOk, setReadOk] = useState(false);
  const [details, setDetails] = useState<Details>({ title: "", customer_name: "", due_at: "", template_label: "" });
  const needs = result.needs_confirmation ?? result.detection?.needs_confirmation ?? [];

  const overrides = useMemo(() => {
    const o: Record<string, string> = {};
    if (encoding && encoding !== result.detection?.profile?.encoding) o.encoding = encoding;
    if (delimiter && delimiter !== result.detection?.profile?.delimiter) o.delimiter = delimiter;
    return o;
  }, [encoding, delimiter, result.detection]);

  const repropose = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<PreviewResult>(`${base}/preview`, { method: "POST", body }),
    onSuccess: (r) => {
      setHeader(r.proposal.header);
      setColumns(r.proposal.columns);
      setMapping(r.proposal.mapping);
      setBasis(undefined);
    },
  });

  const body = useDebounced({ ...overrides, mapping: { ...mapping, constraints: cleanConstraints(mapping.constraints) } }, 300);
  const preview = useQuery({
    queryKey: ["import-preview", id, body],
    queryFn: ({ signal }) => api<PreviewResult>(`${base}/preview`, { method: "POST", body, signal }),
    placeholderData: (prev) => prev,
    enabled: mapping.roles.length > 0,
  });

  const width = Math.max(header.length, mapping.roles.length);
  const records = preview.data?.records ?? result.records ?? [];
  const samples = (i: number) =>
    records
      .filter((r) => r.ordinal > mapping.header_row && (r.values[i] ?? "").trim())
      .slice(0, 2)
      .map((r) => r.values[i]!);

  const setRole = (i: number, role: Role) => {
    setMapping((m) => {
      const roles = [...m.roles];
      while (roles.length <= i) roles.push("ignored");
      roles[i] = role;
      const writable = WRITABLE_ROLES.includes(role);
      const constraints = { ...m.constraints };
      if (!writable) delete constraints[String(i)];
      else if (role !== "response" && constraints[String(i)]) constraints[String(i)] = { max_length: constraints[String(i)]!.max_length };
      return {
        ...m,
        roles,
        write_authorized: writable ? m.write_authorized : m.write_authorized.filter((x) => x !== i),
        constraints,
      };
    });
  };
  const setAuthorized = (i: number, on: boolean) =>
    setMapping((m) => ({
      ...m,
      write_authorized: on ? [...new Set([...m.write_authorized, i])].sort((a, b) => a - b) : m.write_authorized.filter((x) => x !== i),
    }));
  const setConstraint = (i: number, c: ColumnConstraint) => setMapping((m) => ({ ...m, constraints: { ...m.constraints, [String(i)]: c } }));

  const errors = preview.data?.mapping_errors ?? [];
  const stale = preview.isFetching || JSON.stringify(body.mapping) !== JSON.stringify({ ...mapping, constraints: cleanConstraints(mapping.constraints) });
  const noWrites = !history && mapping.write_authorized.length === 0;
  const canConfirm = !stale && errors.length === 0 && preview.data?.counts !== undefined && (needs.length === 0 || readOk);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!canConfirm) return;
    const m = { ...mapping, constraints: cleanConstraints(mapping.constraints) };
    confirm.mutate(history ? { ...overrides, mapping: m } : { ...overrides, mapping: m, ...detailsBody(details) });
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-6">
      {result.state === "revalidation_required" && result.header_diff && (
        <Alert tone="warning" title={`This looks like a changed version of “${result.template?.label}”`}>
          <p>The columns differ from the approved structure, so it has to be confirmed again. The suggestion below is aligned by column name, then position.</p>
          <ul className="mt-1 list-disc pl-4">
            {result.header_diff.added.length > 0 && <li>Added: {result.header_diff.added.join(", ")}</li>}
            {result.header_diff.removed.length > 0 && <li>Removed: {result.header_diff.removed.join(", ")}</li>}
            {result.header_diff.renamed.map((r) => (
              <li key={r.position}>
                Column {r.position + 1} renamed: “{r.from}” → “{r.to}”
              </li>
            ))}
            {result.header_diff.reordered.length > 0 && <li>Moved: {result.header_diff.reordered.join(", ")}</li>}
          </ul>
        </Alert>
      )}
      {result.state === "new_template" && (
        <Alert tone="info" title="New template">
          This layout hasn't been seen before. Check how each column is used. Answers are written only into columns you authorize.
        </Alert>
      )}

      <section aria-labelledby="read-h" className="flex flex-col gap-3">
        <h2 id="read-h" className="text-base font-semibold text-fg">How the file is read</h2>
        {needs.map((n) => (
          <Alert key={n} tone="warning">
            {NEED_LABELS[n] ?? n}
          </Alert>
        ))}
        {(result.detection?.non_ascii ?? []).length > 0 && (
          <div className="rounded-md border border-border p-3 text-sm">
            <p className="mb-1 font-medium text-fg">Characters outside plain ASCII</p>
            <ul className="grid gap-1 sm:grid-cols-2">
              {result.detection!.non_ascii!.map((c) => (
                <li key={c.codepoint} className="flex gap-2">
                  <span className="w-6 text-center font-semibold">{c.char}</span>
                  <span className="text-fg-muted">{c.codepoint}</span>
                  <span className="truncate text-fg-muted">…{c.context}…</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <div className="flex flex-wrap items-end gap-4">
          <Field label="Encoding">
            <Select
              value={encoding}
              onChange={(e) => {
                setEncoding(e.target.value);
                repropose.mutate({ ...overrides, encoding: e.target.value, header_row: mapping.header_row });
              }}
              className="w-44"
            >
              {ENCODINGS.map((x) => (
                <option key={x.value} value={x.value}>
                  {x.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Delimiter">
            <Select
              value={delimiter}
              onChange={(e) => {
                setDelimiter(e.target.value);
                repropose.mutate({ ...overrides, delimiter: e.target.value, header_row: mapping.header_row });
              }}
              className="w-44"
            >
              {DELIMITERS.map((x) => (
                <option key={x.value} value={x.value}>
                  {x.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Header row" hint="The row with the column names.">
            <Input
              type="number"
              min={1}
              value={mapping.header_row + 1}
              onChange={(e) => {
                const n = Math.max(0, Number(e.target.value) - 1);
                if (Number.isFinite(n)) repropose.mutate({ ...overrides, header_row: n });
              }}
              className="w-24"
            />
          </Field>
          {result.document.size_bytes > 0 && <p className="pb-2 text-xs text-fg-muted">{formatBytes(result.document.size_bytes)}</p>}
        </div>
        {repropose.error && <ErrorState title="Couldn't re-read the file" error={repropose.error} saved="nothing" />}
        {needs.length > 0 && <Checkbox label="The characters and columns look right" checked={readOk} onChange={(e) => setReadOk(e.target.checked)} />}
      </section>

      <section aria-labelledby="cols-h" className="flex flex-col gap-3">
        <h2 id="cols-h" className="text-base font-semibold text-fg">Columns</h2>
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full text-sm">
            <caption className="sr-only">Column roles</caption>
            <thead className="bg-surface-sunken text-left text-xs text-fg-muted">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">Column</th>
                <th scope="col" className="px-3 py-2 font-medium">Sample values</th>
                <th scope="col" className="px-3 py-2 font-medium">Used as</th>
                <th scope="col" className="px-3 py-2 font-medium">Basis</th>
                {!history && <th scope="col" className="px-3 py-2 font-medium">Write answers here</th>}
              </tr>
            </thead>
            <tbody>
              {Array.from({ length: width }, (_, i) => {
                const role = (mapping.roles[i] ?? "ignored") as Role;
                const writable = WRITABLE_ROLES.includes(role);
                const label = header[i]?.trim() || `Column ${i + 1}`;
                const conf = confidenceLabel(columns[i]?.confidence);
                return (
                  <tr key={i} className="border-t border-border align-top">
                    <th scope="row" className="px-3 py-2 text-left font-medium text-fg">
                      <span className="mr-1 text-fg-muted">{i + 1}.</span>
                      {label}
                    </th>
                    <td className="max-w-56 px-3 py-2 text-xs text-fg-muted">
                      {samples(i).map((s, k) => (
                        <div key={k} className="truncate" title={s}>
                          {s}
                        </div>
                      ))}
                    </td>
                    <td className="px-3 py-2">
                      <Select aria-label={`Use of column ${label}`} value={role} onChange={(e) => setRole(i, e.target.value as Role)} className="w-60">
                        {ROLE_OPTIONS.map((o) => (
                          <option key={o.value} value={o.value}>
                            {o.label}
                          </option>
                        ))}
                      </Select>
                      <p className="mt-1 w-60 text-xs text-fg-muted">{ROLE_HELP[role]}</p>
                    </td>
                    <td className="px-3 py-2 text-xs">
                      {basis?.[i] ? <span className="text-fg-muted">{BASIS[basis[i]!] ?? basis[i]}</span> : <Badge tone={conf.tone}>{conf.text}</Badge>}
                    </td>
                    {!history && <td className="px-3 py-2">
                      {writable ? (
                        <div className="flex flex-col gap-2">
                          <Checkbox
                            label="Authorized"
                            aria-label={`Write answers into ${label}`}
                            checked={mapping.write_authorized.includes(i)}
                            onChange={(e) => setAuthorized(i, e.target.checked)}
                          />
                          {mapping.write_authorized.includes(i) && (
                            <ConstraintEditor role={role} label={label} value={mapping.constraints[String(i)] ?? {}} hints={columns[i]?.hints ?? []} onChange={(c) => setConstraint(i, c)} />
                          )}
                        </div>
                      ) : (
                        <span className="text-xs text-fg-muted">Never written</span>
                      )}
                    </td>}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        {noWrites && (
          <Alert tone="warning">No column is authorized for answers. You can still answer in the app, but the export will equal the original.</Alert>
        )}
        {errors.length > 0 && (
          <Alert tone="danger" title="This structure can't be used yet">
            <ul className="list-disc pl-4">
              {errors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          </Alert>
        )}
        {preview.error && <ErrorState title="Couldn't check this structure" error={preview.error} onRetry={() => preview.refetch()} />}
        <Counts counts={preview.data?.counts} questions={preview.data?.questions} prefilled={preview.data?.prefilled} />
        {(preview.data?.warnings ?? []).length > 0 && (
          <Alert tone="warning" title="Notes about this file">
            <ul className="list-disc pl-4">
              {preview.data!.warnings!.slice(0, 10).map((w, k) => (
                <li key={k}>{w.message}</li>
              ))}
            </ul>
          </Alert>
        )}
        <details>
          <summary className="cursor-pointer text-sm font-medium text-fg">First rows of the file</summary>
          <div className="mt-2">
            <RecordsPreview records={records} headerRow={mapping.header_row} width={width} />
          </div>
        </details>
      </section>

      {!history && <DetailsFields value={details} onChange={setDetails} showTemplate={result.state !== "confirm_profile"} />}
      {confirm.error && <ErrorState title={history ? "Couldn't import this file" : "Couldn't create the questionnaire"} error={confirm.error} saved="nothing" />}
      <div className="flex items-center justify-end gap-3">
        {!canConfirm && <p className="text-xs text-fg-muted">{stale ? "Checking…" : needs.length && !readOk ? "Confirm how the file is read first." : ""}</p>}
        <Button type="submit" variant="primary" loading={confirm.isPending} disabled={!canConfirm}>
          {history ? "Confirm structure and import" : "Confirm structure and create"}
        </Button>
      </div>
    </form>
  );
}

export function ImportPage({ session }: { session: SessionInfo }) {
  const { documentId = "" } = useParams();
  const location = useLocation();
  const fromUpload = (location.state as ImportResult | null) ?? null;
  const [review, setReview] = useState(false);
  const loaded = useQuery({
    queryKey: ["import", documentId],
    queryFn: () => api<ImportResult & { questionnaire_id?: string | null }>(`/api/imports/${documentId}`),
    enabled: !fromUpload && can.manageQuestionnaires(session),
  });
  if (!can.manageQuestionnaires(session)) return <PermissionDenied what="imports" />;
  const result = fromUpload ?? loaded.data;

  let body;
  if (!result) body = loaded.error ? <ErrorState title="Couldn't load this import" error={loaded.error} onRetry={() => loaded.refetch()} /> : <LoadingBlock label="Loading import" />;
  else if (result.state === "unsupported" || result.state === "failed") {
    const p = result.document.parse_error;
    body = (
      <Alert tone="danger" title={result.state === "unsupported" ? "This file type isn't supported" : "This file couldn't be read"}>
        <p>
          {p?.message}
          {p?.line ? ` (line ${p.line})` : ""}. Nothing was imported; the upload is kept for the audit trail.
        </p>
        <p className="mt-1">Export the questionnaire from its source as CSV and upload it again.</p>
      </Alert>
    );
  } else if (result.state === "recognized" && !review) body = <Recognized result={result} onReview={() => setReview(true)} />;
  else if (["recognized", "new_template", "revalidation_required", "confirm_profile"].includes(result.state))
    body = <ConfirmStructure result={result} startFrom={result.state === "recognized" ? "template" : "proposal"} />;
  else {
    const qid = (result as { questionnaire_id?: string | null }).questionnaire_id;
    body = qid ? (
      <Alert tone="success" title="Already imported">
        <Link to={`/questionnaires/${qid}`} className="font-medium underline">
          Open the questionnaire
        </Link>
      </Alert>
    ) : (
      <Alert tone="warning" title="This import is closed">
        It can no longer be confirmed. Upload the file again.
      </Alert>
    );
  }

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-4">
      <Link to="/questionnaires" className="inline-flex items-center gap-1 text-sm text-fg-muted hover:text-fg">
        <ArrowLeft size={14} aria-hidden="true" /> Questionnaires
      </Link>
      <div className="flex items-center gap-2">
        {result && (result.state === "unsupported" || result.state === "failed") ? (
          <FileWarning size={20} aria-hidden="true" className="text-danger" />
        ) : (
          <CheckCircle2 size={20} aria-hidden="true" className="text-fg-muted" />
        )}
        <h1 className="text-xl font-semibold text-fg">{result?.document.filename ?? "Import"}</h1>
      </div>
      {body}
    </div>
  );
}
