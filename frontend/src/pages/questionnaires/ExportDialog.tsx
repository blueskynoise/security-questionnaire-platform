import * as RD from "@radix-ui/react-dialog";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Download, Info, X, XCircle } from "lucide-react";
import { useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Checkbox, Input, Select } from "../../components/ui/Form";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, newIdempotencyKey, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDateTime } from "../../lib/format";
import { CHECK_LABELS, formatBytes, type ExportIssue, type ExportPlan, type ExportRecord, type ExportResult, type Questionnaire } from "../../lib/questionnaires";
import { can } from "../../lib/session";

type Kind = "working" | "completed";

const SEVERITY = {
  block: { icon: XCircle, tone: "text-danger", label: "Blocks export" },
  warn: { icon: AlertTriangle, tone: "text-warning", label: "Warning" },
  info: { icon: Info, tone: "text-info", label: "Note" },
} as const;

// Which recorded decision clears which check. Each covers one value of one approved version only.
const ACK_KIND: Record<string, string> = { V7: "formula", V8: "internal_reference", no_destination: "not_exported" };

function AckForm({ issue, questionnaireId, onDone }: { issue: ExportIssue; questionnaireId: string; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const exclude = issue.check === "no_destination";
  const ack = useMutation({
    mutationFn: () =>
      api(`/api/questions/${issue.question_uuid}/acknowledgments`, {
        method: "POST",
        body: { slot: issue.slot ?? "text", kind: ACK_KIND[issue.check], reason: reason.trim() },
      }),
    onSuccess: onDone,
  });
  return (
    <form
      className="mt-1 flex flex-wrap items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (reason.trim()) ack.mutate();
      }}
      data-questionnaire={questionnaireId}
    >
      <Input
        aria-label={exclude ? `Reason to leave out ${issue.question}` : `Reason to allow ${issue.question}`}
        placeholder={exclude ? "Why it doesn't need to go in the file" : "Why this exact text must be sent"}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        className="h-8 max-w-xs text-xs"
      />
      <Button size="sm" type="submit" loading={ack.isPending} disabled={!reason.trim()}>
        {exclude ? "Leave out of the file" : "Allow this value"}
      </Button>
      {ack.error && <span className="text-xs text-danger">{ack.error.message}</span>}
    </form>
  );
}

function Issues({ plan, session, questionnaireId, onGoTo, onAcked }: { plan: ExportPlan; session: SessionInfo; questionnaireId: string; onGoTo: (id: string) => void; onAcked: () => void }) {
  const groups = new Map<string, ExportIssue[]>();
  for (const i of plan.issues) groups.set(`${i.severity}:${i.check}`, [...(groups.get(`${i.severity}:${i.check}`) ?? []), i]);
  const order = { block: 0, warn: 1, info: 2 };
  const keys = [...groups.keys()].sort((a, b) => order[a.split(":")[0] as keyof typeof order] - order[b.split(":")[0] as keyof typeof order]);
  if (!keys.length) return <Alert tone="success">No problems found.</Alert>;
  return (
    <ul className="flex flex-col gap-2">
      {keys.map((k) => {
        const items = groups.get(k)!;
        const first = items[0]!;
        const S = SEVERITY[first.severity];
        const ackable = first.check in ACK_KIND && first.severity === "block";
        const questions = (first.detail?.questions as string[] | undefined) ?? [];
        return (
          <li key={k} className="rounded-md border border-border p-3 text-sm">
            <div className="flex items-start gap-2">
              <S.icon size={16} aria-hidden="true" className={cn("mt-0.5 shrink-0", S.tone)} />
              <div className="min-w-0 flex-1">
                <p className="font-medium text-fg" title={`Check ${first.check}`}>
                  <span className="sr-only">{S.label}: </span>
                  {CHECK_LABELS[first.check] ?? first.check}
                  {items.length > 1 && <span className="text-fg-muted"> · {items.length}</span>}
                </p>
                {items.length === 1 && !first.question && <p className="text-fg-muted">{first.message}</p>}
                {questions.length > 0 && <p className="text-xs text-fg-muted">{questions.slice(0, 12).join(", ")}{questions.length > 12 ? "…" : ""}</p>}
                {items.some((i) => i.question) && (
                  <ul className="mt-1 flex flex-col gap-1">
                    {items.slice(0, 50).map((i, n) => (
                      <li key={n}>
                        <button type="button" className="font-medium text-accent underline" onClick={() => i.question_uuid && onGoTo(i.question_uuid)}>
                          {i.question}
                        </button>{" "}
                        <span className="text-fg-muted">
                          {i.message}
                          {i.slot ? ` (${i.slot === "choice" ? "response" : "explanation"})` : ""}
                          {Array.isArray(i.detail?.matches) ? `: ${(i.detail.matches as string[]).join(", ")}` : ""}
                        </span>
                        {ackable && i.question_uuid && can.acknowledgeValues(session) && <AckForm issue={i} questionnaireId={questionnaireId} onDone={onAcked} />}
                      </li>
                    ))}
                    {items.length > 50 && <li className="text-xs text-fg-muted">and {items.length - 50} more</li>}
                  </ul>
                )}
                {ackable && !can.acknowledgeValues(session) && (
                  <p className="mt-1 text-xs text-fg-muted">
                    {first.check === "no_destination"
                      ? "An approver or administrator can record that these answers stay out of the file, or the template mapping can give them a column."
                      : "An approver or administrator can allow these values, or edit the answers."}
                  </p>
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function PastExports({ questionnaireId }: { questionnaireId: string }) {
  const qc = useQueryClient();
  const toast = useToast();
  const list = useQuery({ queryKey: ["exports", questionnaireId], queryFn: () => api<ExportRecord[]>(`/api/questionnaires/${questionnaireId}/exports`) });
  const outcome = useMutation({
    mutationFn: ({ id, value }: { id: string; value: string }) => api(`/api/exports/${id}/reimport-outcome`, { method: "POST", body: { outcome: value } }),
    onSuccess: () => {
      toast("Outcome recorded.");
      void qc.invalidateQueries({ queryKey: ["exports", questionnaireId] });
    },
    onError: (e) => toast(e.message, "danger"),
  });
  if (!list.data?.length) return null;
  return (
    <section aria-labelledby="past-h" className="flex flex-col gap-2">
      <h3 id="past-h" className="text-sm font-semibold text-fg">Previous exports</h3>
      <ul className="flex flex-col gap-1 text-sm">
        {list.data.slice(0, 8).map((e) => (
          <li key={e.id} className="flex flex-wrap items-center gap-2 border-b border-border py-1.5 last:border-0">
            <a href={`/api/exports/${e.id}/download`} className="font-medium text-accent underline">
              {e.filename}
            </a>
            <span className="text-xs text-fg-muted">
              {e.created_at && formatDateTime(e.created_at)} · {e.writes_count} fields · {formatBytes(e.size_bytes)}
            </span>
            <Select
              aria-label={`Did ${e.filename} import back into the customer's system?`}
              value={e.reimport_outcome ?? ""}
              onChange={(ev) => ev.target.value && outcome.mutate({ id: e.id, value: ev.target.value })}
              className="ml-auto h-8 w-48 text-xs"
            >
              <option value="">Reimport: not recorded</option>
              <option value="accepted">Reimport accepted</option>
              <option value="partial">Partly accepted</option>
              <option value="rejected">Rejected</option>
            </Select>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function ExportDialog({
  questionnaire,
  session,
  open,
  onOpenChange,
  onGoTo,
}: {
  questionnaire: Questionnaire;
  session: SessionInfo;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onGoTo: (questionId: string) => void;
}) {
  const qc = useQueryClient();
  const id = questionnaire.id;
  const [kind, setKind] = useState<Kind>(questionnaire.progress.resolved === questionnaire.progress.total ? "completed" : "working");
  const [extend, setExtend] = useState(false);
  const [clear, setClear] = useState(false);
  const [done, setDone] = useState<ExportResult | null>(null);
  const [key, setKey] = useState(newIdempotencyKey);
  const options = { kind, confirm_structural_extensions: extend, clear_unapproved_values: clear };
  const plan = useQuery({
    queryKey: ["export-plan", id, options],
    queryFn: () => api<ExportPlan>(`/api/questionnaires/${id}/export-plan`, { method: "POST", body: options }),
    gcTime: 0,
  });
  const generate = useMutation({
    // A refused export answers 422 (the attempt is recorded); the plan is then re-checked.
    mutationFn: () => api<ExportResult>(`/api/questionnaires/${id}/exports`, { method: "POST", body: options, idempotencyKey: key }),
    onSuccess: (r) => {
      setDone(r);
      setKey(newIdempotencyKey());
      void qc.invalidateQueries({ queryKey: ["exports", id] });
    },
    onError: () => {
      setKey(newIdempotencyKey());
      void plan.refetch();
    },
  });
  const p = plan.data;
  const hasExtension = p?.issues.some((i) => i.check === "structural_extension");
  const hasUnapproved = clear || p?.issues.some((i) => i.check === "unapproved_existing_value");

  return (
    <RD.Root open={open} onOpenChange={onOpenChange}>
      <RD.Portal>
        <RD.Overlay className="animate-fade fixed inset-0 z-40 bg-black/50" />
        <RD.Content className="animate-pop fixed top-[6vh] left-1/2 z-50 flex max-h-[88vh] w-[calc(100vw-2rem)] max-w-3xl -translate-x-1/2 flex-col rounded-xl border border-border bg-surface-raised shadow-raised">
          <div className="flex items-start justify-between gap-4 border-b border-border px-6 py-5">
            <div>
              <RD.Title className="text-base font-semibold text-fg">Export into the customer's template</RD.Title>
              <RD.Description className="text-sm text-fg-muted">Only approved answers are written, and only into authorized columns. Everything else stays exactly as received.</RD.Description>
            </div>
            <RD.Close aria-label="Close" className="rounded-md p-1 text-fg-muted hover:bg-surface-sunken hover:text-fg">
              <X size={16} aria-hidden="true" />
            </RD.Close>
          </div>
          <div className="flex-1 overflow-auto px-6 py-5">
            <div className="flex flex-col gap-6">
              <fieldset className="flex flex-col gap-2">
                <legend className="mb-1 text-sm font-medium text-fg">What to export</legend>
                <div className="grid gap-2 sm:grid-cols-3">
                  {(
                    [
                      ["working", "Working copy", "Approved answers so far. The file name says it's incomplete."],
                      ["completed", "Completed", "Every question resolved. Ready to send."],
                    ] as const
                  ).map(([value, label, hint]) => (
                    <label key={value} className={cn("flex cursor-pointer items-start gap-2.5 rounded-md border p-3 text-sm", kind === value ? "border-accent bg-accent-subtle" : "border-border")}>
                      <input
                        type="radio"
                        name="export-kind"
                        value={value}
                        checked={kind === value}
                        onChange={() => {
                          setKind(value);
                          setDone(null);
                        }}
                        className="mt-0.5 shrink-0 accent-[var(--sqp-accent)]"
                      />
                      <span>
                        <span className="block font-medium text-fg">{label}</span>
                        <span className="block text-xs text-fg-muted">{hint}</span>
                      </span>
                    </label>
                  ))}
                  <a href={`/api/questionnaires/${id}/original`} className="flex items-start gap-2.5 rounded-md border border-border p-3 text-sm hover:bg-surface-sunken">
                    <Download size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
                    <span>
                      <span className="block font-medium text-fg">Original</span>
                      <span className="block text-xs text-fg-muted">The file as received, byte for byte.</span>
                    </span>
                  </a>
                </div>
              </fieldset>

              {plan.isLoading && <LoadingBlock label="Checking the export" rows={3} />}
              {plan.error && <ErrorState title="Couldn't check the export" error={plan.error} onRetry={() => plan.refetch()} />}
              {p && (
                <>
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    <Badge tone="success" icon={<CheckCircle2 size={12} />}>
                      {p.compatibility_label}
                    </Badge>
                    <span className="text-fg-muted">
                      {p.template.label} · structure v{p.template.version}
                    </span>
                    <span className="ml-auto font-mono text-xs text-fg-muted">{p.filename}</span>
                  </div>
                  <p className="text-xs text-fg-muted">
                    “Structure preserved” means the file keeps its encoding, delimiter, quoting, rows and columns. Whether the customer's system accepts it back hasn't been verified for this template.
                  </p>

                  <section aria-labelledby="checks-h" className="flex flex-col gap-2">
                    <h3 id="checks-h" className="text-sm font-semibold text-fg">
                      Checks {p.blocking > 0 && <span className="text-danger">· {p.blocking} blocking</span>}
                    </h3>
                    <Issues plan={p} session={session} questionnaireId={id} onGoTo={onGoTo} onAcked={() => void plan.refetch()} />
                    {hasExtension && (
                      <Checkbox
                        label="Add the missing empty columns to those short rows"
                        description="Some rows end before the answer column. Writing there adds empty fields to just those rows."
                        checked={extend}
                        onChange={(e) => setExtend(e.target.checked)}
                      />
                    )}
                    {hasUnapproved && (
                      <Checkbox
                        label="Clear values in the file that aren't part of an approved answer"
                        description="Some approved answers leave a field empty that already holds text in the file. Clearing empties those fields; the changes list shows each one."
                        checked={clear}
                        onChange={(e) => setClear(e.target.checked)}
                      />
                    )}
                  </section>

                  <section aria-labelledby="changes-h" className="flex flex-col gap-2">
                    <h3 id="changes-h" className="text-sm font-semibold text-fg">
                      Changes to the file: {p.changes.length} field{p.changes.length === 1 ? "" : "s"}
                      {p.unchanged > 0 && <span className="font-normal text-fg-muted"> · {p.unchanged} already identical</span>}
                    </h3>
                    {p.changes.length === 0 ? (
                      <p className="text-sm text-fg-muted">Nothing would change: the export would equal the original.</p>
                    ) : (
                      <div className="max-h-72 overflow-auto rounded-md border border-border">
                        <table className="w-full text-xs">
                          <caption className="sr-only">Fields the export writes</caption>
                          <thead className="sticky top-0 bg-surface-sunken text-left text-fg-muted">
                            <tr>
                              <th scope="col" className="px-2 py-1 font-medium">Question</th>
                              <th scope="col" className="px-2 py-1 font-medium">Field</th>
                              <th scope="col" className="px-2 py-1 font-medium">Now in the file</th>
                              <th scope="col" className="px-2 py-1 font-medium">Will be</th>
                            </tr>
                          </thead>
                          <tbody>
                            {p.changes.slice(0, 300).map((c, n) => (
                              <tr key={n} className="border-t border-border align-top">
                                <td className="px-2 py-1 whitespace-nowrap">
                                  <button type="button" className="font-medium text-accent underline" onClick={() => onGoTo(c.question_id)}>
                                    {c.display_id}
                                  </button>
                                </td>
                                <td className="px-2 py-1 whitespace-nowrap text-fg-muted">{c.location}</td>
                                <td className="max-w-40 px-2 py-1 text-fg-muted">
                                  <span className="line-clamp-2">{c.original || "(empty)"}</span>
                                  {c.replaces_existing && <Badge tone="warning">Replaces existing</Badge>}
                                </td>
                                <td className="max-w-56 px-2 py-1 text-fg">
                                  <span className="line-clamp-3 whitespace-pre-wrap">{c.value}</span>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                        {p.changes.length > 300 && <p className="p-2 text-xs text-fg-muted">and {p.changes.length - 300} more</p>}
                      </div>
                    )}
                  </section>
                </>
              )}

              {done?.export && (
                <Alert tone="success" title="Export ready">
                  <p>
                    Verified after writing: only the listed fields differ from the original.{" "}
                    <a href={`/api/exports/${done.export.id}/download`} className="inline-flex items-center gap-1 font-medium underline">
                      <Download size={14} aria-hidden="true" /> Download {done.export.filename}
                    </a>
                  </p>
                  <p className="mt-1 text-xs">Nothing is sent to the customer automatically.</p>
                </Alert>
              )}
              {generate.error && !(generate.error instanceof ApiError && generate.error.status === 422) && (
                <ErrorState title="Export failed" error={generate.error} saved="nothing" />
              )}
              {generate.error instanceof ApiError && generate.error.status === 422 && (
                <Alert tone="danger" title="Not exported">
                  The checks above block this export. The attempt was recorded; nothing was written.
                </Alert>
              )}
              <PastExports questionnaireId={id} />
            </div>
          </div>
          <div className="flex items-center justify-end gap-2 border-t border-border px-6 py-4">
            <Button onClick={() => onOpenChange(false)}>Close</Button>
            <Button variant="primary" onClick={() => generate.mutate()} loading={generate.isPending} disabled={!p?.can_export || plan.isFetching}>
              {kind === "working" ? "Generate working copy" : "Generate completed file"}
            </Button>
          </div>
        </RD.Content>
      </RD.Portal>
    </RD.Root>
  );
}
