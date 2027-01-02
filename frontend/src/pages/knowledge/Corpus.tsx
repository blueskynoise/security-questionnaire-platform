import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, Clock, Flag, Pause, Pencil, Play, Plus, RotateCcw, Search, ShieldCheck, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { AiAccessLine } from "../../components/AiReadiness";
import { DisclosureBadge } from "../../components/domain/Badges";
import { DiffView } from "../../components/domain/Evidence";
import { Badge, type Tone } from "../../components/ui/Badge";
import { Button, buttonClass } from "../../components/ui/Button";
import { Alert, EmptyState, ErrorState, KeyboardHint, LoadingBlock, PermissionDenied } from "../../components/ui/Feedback";
import { Field, Input, Select, Textarea } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { PageHeader } from "../../components/ui/Page";
import { Tabs } from "../../components/ui/Tabs";
import { useToast } from "../../components/ui/Toast";
import { useAddress } from "../../lib/address";
import { api, type Person, type Scope, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDate, formatDateTime, formatNumber, plural } from "../../lib/format";
import {
  APPLICABILITY_LABELS,
  DISCLOSURE_LABELS,
  emptyRevision,
  FLAG_TRIGGER_LABELS,
  FRESHNESS_LABELS,
  KNOWLEDGE_KEY,
  knowledgeApi,
  knowledgeCan,
  NDA_LABELS,
  RELATION_LABELS,
  revisionBody,
  SOURCE_LABELS,
  STATUS_LABELS,
  type Applicability,
  type Disclosure,
  type Freshness,
  type FreshnessState,
  type ItemDetail,
  type ItemStatus,
  type ItemSummary,
  type ListParams,
  type Maintenance,
  type NdaRule,
  type RelatedItem,
  type RevisionBody,
  type Summary,
} from "../../lib/knowledge";
import { standing } from "../../lib/search";
import { can } from "../../lib/session";
import { useTyped } from "../../lib/typed";

const STATUS_TONE: Record<ItemStatus, Tone> = {
  draft: "neutral",
  approved: "success",
  suspended: "warning",
  archived: "neutral",
  rejected: "danger",
};
const FRESH_TONE: Record<FreshnessState, Tone> = { current: "success", due_soon: "info", stale: "warning", never_verified: "neutral" };

function roles(s: SessionInfo): string[] {
  return s.person?.roles ?? [];
}

function isTyping(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  return !!el?.closest?.("input, textarea, select, [contenteditable], [role=dialog]");
}

export function FreshnessTag({ f }: { f: Freshness }) {
  const title = f.last_verified_at
    ? `Last confirmed ${formatDate(f.last_verified_at)}. Next review ${f.review_due_at ? formatDate(f.review_due_at) : "not planned"}, every ${f.interval_days} days.`
    : "Nobody has confirmed it yet.";
  return (
    <Badge tone={FRESH_TONE[f.state]} icon={<Clock size={12} />} title={title}>
      {FRESHNESS_LABELS[f.state]}
    </Badge>
  );
}

const SHARE_HINT: Record<Disclosure, string> = {
  unknown: "Say first who may see it.",
  external: "Anyone may see it.",
  nda: "Customers under NDA may see it.",
  internal: "Only your own people may see it. It never goes into an answer.",
  restricted: "Only people with restricted access may see it. It never goes into an answer.",
};

// --- Editor: create or revise ---------------------------------------------------------------------

function splitList(v: string): string[] {
  return v
    .split(/[,\n]/)
    .map((x) => x.trim())
    .filter(Boolean);
}

function RelatedPanel({ statement, exclude, onPick }: { statement: string; exclude?: string; onPick?: (r: RelatedItem) => void }) {
  const [debounced, setDebounced] = useState(statement);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(statement), 350);
    return () => clearTimeout(t);
  }, [statement]);
  const q = useQuery({
    queryKey: [...KNOWLEDGE_KEY, "related", debounced, exclude],
    queryFn: () => knowledgeApi.related(debounced, exclude),
    enabled: debounced.trim().length >= 12,
  });
  const items = q.data?.items ?? [];
  if (!items.length) return null;
  return (
    <section aria-labelledby="related-h" className="flex flex-col gap-1 rounded-md border border-border p-2">
      <h3 id="related-h" className="text-xs font-semibold text-fg">
        Similar statements you already have
      </h3>
      <ul className="flex flex-col gap-1">
        {items.map((r) => (
          <li key={r.id} className="flex items-start gap-2 text-sm">
            <Badge tone={r.label === "potential_conflict" ? "warning" : r.label === "possible_duplicate" ? "info" : "neutral"}>
              {RELATION_LABELS[r.label]}
            </Badge>
            <span className="min-w-0 flex-1">
              <span className="font-mono text-xs text-fg-muted">{r.display_id}</span> {r.statement}
            </span>
            {onPick && (
              <Button size="sm" variant="ghost" onClick={() => onPick(r)}>
                Update this instead
              </Button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function RevisionFields({
  value,
  onChange,
  scopes,
}: {
  value: RevisionBody;
  onChange: (v: RevisionBody) => void;
  scopes: Scope[];
}) {
  const set = (patch: Partial<RevisionBody>) => onChange({ ...value, ...patch });
  const [customers, setCustomers] = useState(value.customer_refs.join(", "));
  const [ndaCustomers, setNdaCustomers] = useState(value.nda_customer_refs.join(", "));
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <Field label="Where does this apply?" hint="Undecided is never treated as everything.">
        <Select value={value.applicability} onChange={(e) => set({ applicability: e.target.value as Applicability })}>
          {(Object.keys(APPLICABILITY_LABELS) as Applicability[]).map((a) => (
            <option key={a} value={a}>
              {APPLICABILITY_LABELS[a]}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Who may see it?">
        <Select value={value.disclosure} onChange={(e) => set({ disclosure: e.target.value as Disclosure })}>
          {(Object.keys(DISCLOSURE_LABELS) as Disclosure[]).map((d) => (
            <option key={d} value={d}>
              {DISCLOSURE_LABELS[d]}
            </option>
          ))}
        </Select>
      </Field>
      {value.applicability === "scoped" && (
        <fieldset className="sm:col-span-2">
          <legend className="text-sm font-medium text-fg">Products</legend>
          {scopes.length === 0 ? (
            <p className="text-xs text-fg-muted">None are defined yet. Add them under Settings, Scopes.</p>
          ) : (
            <div className="mt-1 flex flex-wrap gap-3">
              {scopes
                .filter((s) => s.status === "active")
                .map((s) => (
                  <label key={s.id} className="flex items-center gap-1.5 text-sm text-fg">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-[var(--sqp-accent)]"
                      checked={value.scope_ids.includes(s.id)}
                      onChange={(e) =>
                        set({ scope_ids: e.target.checked ? [...value.scope_ids, s.id] : value.scope_ids.filter((x) => x !== s.id) })
                      }
                    />
                    {s.name}
                  </label>
                ))}
            </div>
          )}
        </fieldset>
      )}
      {value.applicability === "customer_specific" && (
        <Field label="Customers" hint="Comma-separated. Compared ignoring case and spacing." className="sm:col-span-2">
          <Input
            value={customers}
            onChange={(e) => {
              setCustomers(e.target.value);
              set({ customer_refs: splitList(e.target.value) });
            }}
          />
        </Field>
      )}
      {value.disclosure === "nda" && (
        <>
          <Field label="Which customers under NDA?" hint="Having an NDA is not enough by itself.">
            <Select value={value.nda_authorization} onChange={(e) => set({ nda_authorization: e.target.value as NdaRule })}>
              {(Object.keys(NDA_LABELS) as NdaRule[]).map((n) => (
                <option key={n} value={n}>
                  {NDA_LABELS[n]}
                </option>
              ))}
            </Select>
          </Field>
          {value.nda_authorization === "listed_customers" && (
            <Field label="Listed customers" hint="Comma-separated.">
              <Input
                value={ndaCustomers}
                onChange={(e) => {
                  setNdaCustomers(e.target.value);
                  set({ nda_customer_refs: splitList(e.target.value) });
                }}
              />
            </Field>
          )}
        </>
      )}
      <Field label="Conditions for sharing (optional)" hint="With a condition, someone has to allow it for each questionnaire." className="sm:col-span-2">
        <Input value={value.disclosure_restrictions ?? ""} onChange={(e) => set({ disclosure_restrictions: e.target.value || null })} maxLength={2000} />
      </Field>
      <Field label="Limitations (optional)" hint="What the statement does not cover. Shown wherever it is used." className="sm:col-span-2">
        <Input value={value.limitations ?? ""} onChange={(e) => set({ limitations: e.target.value || null })} maxLength={2000} />
      </Field>
    </div>
  );
}

export function ItemEditor({
  open,
  onOpenChange,
  item,
  initial,
  onSaved,
  session,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  /** Revise this item; omit to create a new one. */
  item?: ItemDetail;
  initial?: Partial<RevisionBody>;
  onSaved: (d: ItemDetail) => void;
  session: SessionInfo;
}) {
  const toast = useToast();
  const latest = item?.revisions.find((r) => r.is_latest);
  const start = latest ? revisionBody(latest) : { ...emptyRevision(), ...initial };
  const [value, setValue] = useState<RevisionBody>(start);
  const [maintenance, setMaintenance] = useState<Maintenance>("on_demand");
  const [topic, setTopic] = useState("");
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [switchTo, setSwitchTo] = useState<RelatedItem | null>(null);
  useEffect(() => {
    if (open) {
      setValue(latest ? revisionBody(latest) : { ...emptyRevision(), ...initial });
      setReason("");
      setNote("");
      setSwitchTo(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, item?.latest_revision_id]);
  const scopes = useQuery({ queryKey: ["scopes"], queryFn: () => api<Scope[]>("/api/scopes"), enabled: open && can.readScopes(session) });
  const save = useMutation({
    mutationFn: () =>
      item && latest
        ? knowledgeApi.revise(item.id, { ...value, base_revision_id: latest.id, change_reason: reason || null })
        : knowledgeApi.create({ ...value, maintenance, topic: topic || null, note: note || null }),
    onSuccess: (d) => {
      toast(item ? "Saved as a new version. It needs approval." : "Draft created. It needs approval before it is used.");
      onOpenChange(false);
      onSaved(d);
    },
  });
  const accuracyChanged =
    latest &&
    (["statement", "assertion_kind", "applicability", "limitations"] as const).some((k) => (latest as never)[k] !== value[k]);
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={item ? "Change the statement" : "New statement"}
      description={item ? "The current version stays in use until the new one is approved." : "It starts as a draft. Leave open what you don't know."}
      wide
    >
      <div className="flex max-h-[65vh] flex-col gap-3 overflow-y-auto pr-1">
        <Field label="Statement" hint="One verifiable claim, in the words you would send a customer.">
          <Textarea value={value.statement} onChange={(e) => setValue({ ...value, statement: e.target.value })} rows={3} maxLength={4000} autoFocus />
        </Field>
        {!item && <RelatedPanel statement={value.statement} onPick={setSwitchTo} />}
        {switchTo && (
          <Alert tone="info" title="Change that one instead?">
            <Link className="underline" to={`/library?item=${switchTo.id}`} onClick={() => onOpenChange(false)}>Open “{switchTo.statement}”</Link> and change it there, so each fact is kept once.
          </Alert>
        )}
        <RevisionFields key={String(open)} value={value} onChange={setValue} scopes={scopes.data ?? []} />
        {!item && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Review cycle">
              <Select value={maintenance} onChange={(e) => setMaintenance(e.target.value as Maintenance)}>
                <option value="on_demand">Standard</option>
                <option value="maintained">More often</option>
              </Select>
            </Field>
            <Field label="Topic (optional)">
              <Input value={topic} onChange={(e) => setTopic(e.target.value)} maxLength={120} />
            </Field>
            <Field label="Where does this come from? (optional)" className="sm:col-span-2" hint="For example, a policy document.">
              <Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} />
            </Field>
          </div>
        )}
        {item && (
          <>
            <Field label="Why the change? (optional)">
              <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} />
            </Field>
            {latest && (
              <p className="text-xs text-fg-muted">
                {accuracyChanged
                  ? "This changes what it says, so both approvals are needed again."
                  : "Only who may see it changes. It stays confirmed as accurate."}
              </p>
            )}
          </>
        )}
      </div>
      {save.error && <ErrorState title="Not saved" error={save.error} saved="nothing" />}
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button variant="primary" loading={save.isPending} disabled={!value.statement.trim()} onClick={() => save.mutate()}>
          {item ? "Save new version" : "Create draft"}
        </Button>
      </div>
    </Dialog>
  );
}

// --- Detail ---------------------------------------------------------------------------------------

function ReasonDialog({
  open,
  onOpenChange,
  title,
  description,
  required,
  confirm,
  onConfirm,
  pending,
  error,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title: string;
  description?: string;
  required?: boolean;
  confirm: string;
  onConfirm: (reason: string) => void;
  pending: boolean;
  error: unknown;
}) {
  const [reason, setReason] = useState("");
  useEffect(() => {
    if (open) setReason("");
  }, [open]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={title} description={description}>
      <Field label={required ? "Reason (required)" : "Reason (optional)"}>
        <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2} maxLength={2000} autoFocus />
      </Field>
      {error instanceof Error && <ErrorState title="Not done" error={error} saved="nothing" />}
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button variant="primary" loading={pending} disabled={required && !reason.trim()} onClick={() => onConfirm(reason)}>
          {confirm}
        </Button>
      </div>
    </Dialog>
  );
}

const counted = (label: string, n: number) => (n ? `${label} (${n})` : label);

function ApprovalRow({
  d,
  kind,
  session,
  onDone,
}: {
  d: ItemDetail;
  kind: "accuracy" | "disclosure";
  session: SessionInfo;
  onDone: (d: ItemDetail) => void;
}) {
  const latest = d.revisions.find((r) => r.is_latest)!;
  const names = latest.approvals[kind];
  const me = session.person?.id ?? "";
  const mine = latest.approvals[`${kind}_ids` as const].includes(me);
  const decide = useMutation({
    mutationFn: (decision: "approved" | "rejected") => knowledgeApi.decide(d.id, { revision_id: latest.id, kind, decision }),
    onSuccess: onDone,
  });
  const allowed = knowledgeCan.approve(roles(session)) && d.status !== "archived";
  const label = kind === "accuracy" ? "Accurate" : "OK to share";
  const hint =
    kind === "accuracy"
      ? "It is true for everything it applies to."
      : SHARE_HINT[latest.disclosure] + (latest.disclosure === "nda" ? ` ${NDA_LABELS[latest.nda_authorization]}.` : "");
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-md border border-border p-2">
      <span className="flex min-w-48 flex-1 flex-col">
        <span className="text-sm font-medium text-fg">
          {label}
        </span>
        <span className="text-xs text-fg-muted">{hint}</span>
      </span>
      {names.length ? (
        <Badge tone="success" icon={<Check size={12} />}>
          Confirmed by {names.join(", ")}
        </Badge>
      ) : (
        !allowed && <Badge tone="neutral">Not confirmed</Badge>
      )}
      {allowed && !mine && (
        <span className="flex shrink-0 gap-1">
          <Button size="sm" variant="primary" loading={decide.isPending} onClick={() => decide.mutate("approved")}>
            Confirm <KeyboardHint keys={[kind === "accuracy" ? "a" : "d"]} />
          </Button>
          <Button size="sm" variant="ghost" onClick={() => decide.mutate("rejected")}>
            Reject
          </Button>
        </span>
      )}
      {decide.error && (
        <div className="w-full">
          <ErrorState title="Not recorded" error={decide.error} saved="nothing" />
        </div>
      )}
      <KeyBind keys={kind === "accuracy" ? "a" : "d"} enabled={allowed && !mine && !decide.isPending} run={() => decide.mutate("approved")} />
    </div>
  );
}

function KeyBind({ keys, enabled, run }: { keys: string; enabled: boolean; run: () => void }) {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === keys) {
        e.preventDefault();
        run();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  return null;
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col">
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="text-sm text-fg">{children}</dd>
    </div>
  );
}

function Overview({ d, session, onDone }: { d: ItemDetail; session: SessionInfo; onDone: (d: ItemDetail) => void }) {
  const shown = d.approved ?? d.latest!;
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people"), enabled: can.readPeople(session) });
  const edit = knowledgeCan.edit(roles(session));
  const patch = useMutation({
    mutationFn: (body: Parameters<typeof knowledgeApi.patch>[1]) => knowledgeApi.patch(d.id, body),
    onSuccess: onDone,
  });
  return (
    <div className="flex flex-col gap-4">
      <dl className="grid gap-3 sm:grid-cols-3">
        <Fact label="Applies to">
          {APPLICABILITY_LABELS[shown.applicability]}
          {shown.scopes.length > 0 && `: ${shown.scopes.map((s) => s.name).join(", ")}`}
          {shown.customer_refs.length > 0 && `: ${shown.customer_refs.join(", ")}`}
        </Fact>
        <Fact label="Who may see it">
          {DISCLOSURE_LABELS[shown.disclosure]}
          {shown.disclosure === "nda" && ` · ${NDA_LABELS[shown.nda_authorization]}`}
          {shown.nda_customer_refs.length > 0 && `: ${shown.nda_customer_refs.join(", ")}`}
        </Fact>
        <Fact label="Review status">
          <FreshnessTag f={d.freshness} />
          <span className="ml-1 text-xs text-fg-muted">
            {d.freshness.last_verified_at ? `confirmed ${formatDate(d.freshness.last_verified_at)}` : ""}
          </span>
        </Fact>
        {shown.disclosure_restrictions && <Fact label="Conditions for sharing">{shown.disclosure_restrictions}</Fact>}
        {shown.limitations && <Fact label="Limitations">{shown.limitations}</Fact>}
        {d.suggested_customer && (
          <Fact label="Came from a questionnaire for">
            {d.suggested_customer} <span className="text-xs text-fg-muted">(decide whether it applies only there)</span>
          </Fact>
        )}
      </dl>
      <section aria-labelledby="meta-h" className="flex flex-col gap-2">
        <h3 id="meta-h" className="text-sm font-semibold text-fg">
          Keeping it current <span className="font-normal text-fg-muted">(optional)</span>
        </h3>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Field label="Review cycle">
            <Select
              value={d.maintenance}
              disabled={!edit || patch.isPending}
              onChange={(e) => patch.mutate({ version: d.version, set: ["maintenance"], maintenance: e.target.value as Maintenance })}
            >
              <option value="on_demand">Standard</option>
              <option value="maintained">More often</option>
            </Select>
          </Field>
          <Field label="Owner">
            <Select
              value={d.owner?.id ?? ""}
              disabled={!edit || patch.isPending || !people.data}
              onChange={(e) => patch.mutate({ version: d.version, set: ["owner_id"], owner_id: e.target.value || null })}
            >
              <option value="">No owner</option>
              {d.owner && !people.data?.some((p) => p.id === d.owner!.id) && <option value={d.owner.id}>{d.owner.name}</option>}
              {people.data
                ?.filter((p) => p.status === "active")
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.display_name}
                  </option>
                ))}
            </Select>
          </Field>
          <Field label="Review every (days)" hint={d.freshness.interval_source === "workspace" ? `Now ${d.freshness.interval_days}, from the review cycle.` : "Leave empty to follow the review cycle."}>
            <Input
              type="number"
              min={1}
              max={3650}
              defaultValue={d.review_interval_days ?? ""}
              disabled={!edit}
              onBlur={(e) => {
                const v = e.target.value ? Number(e.target.value) : null;
                if (v !== d.review_interval_days) patch.mutate({ version: d.version, set: ["review_interval_days"], review_interval_days: v });
              }}
            />
          </Field>
          <Field label="Topic">
            <Input
              defaultValue={d.topic ?? ""}
              disabled={!edit}
              maxLength={120}
              onBlur={(e) => {
                if ((e.target.value || null) !== d.topic) patch.mutate({ version: d.version, set: ["topic"], topic: e.target.value || null });
              }}
            />
          </Field>
        </div>
        {patch.error && <ErrorState title="Not saved" error={patch.error} saved="nothing" />}
      </section>
    </div>
  );
}

function RevisionsTab({ d }: { d: ItemDetail }) {
  const revs = [...d.revisions].sort((a, b) => b.rev - a.rev);
  return (
    <>
      {d.hidden_revisions > 0 && (
        <p className="mb-2 text-xs text-fg-muted">
          {d.hidden_revisions === 1 ? "1 restricted version is" : `${d.hidden_revisions} restricted versions are`} not shown to you.
        </p>
      )}
      <ol className="flex flex-col gap-3">
      {revs.map((r) => {
        const prev = d.revisions.find((x) => x.rev === r.rev - 1);
        const decisions = d.decisions.filter((x) => x.revision_id === r.id);
        return (
          <li key={r.id} className="rounded-md border border-border p-3">
            <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
              <span className="font-medium text-fg">Version {r.rev}</span>
              {r.is_approved && <Badge tone="success">In use</Badge>}
              {r.is_latest && !r.is_approved && <Badge tone="info">Waiting for approval</Badge>}
              <span>
                {r.author ?? "Unknown"} · {formatDateTime(r.created_at)}
              </span>
              <DisclosureBadge level={r.disclosure} />
              <span>{APPLICABILITY_LABELS[r.applicability]}</span>
            </div>
            {prev && prev.statement !== r.statement ? <DiffView before={prev.statement} after={r.statement} /> : <p className="text-sm text-fg">{r.statement}</p>}
            {r.change_reason && <p className="mt-1 text-xs text-fg-muted">Why: {r.change_reason}</p>}
            {decisions.length > 0 && (
              <ul className="mt-2 flex flex-col gap-0.5 text-xs text-fg-muted">
                {decisions.map((x) => (
                  <li key={x.id}>
                    {x.kind === "accuracy" ? "Accurate" : "OK to share"}: {x.decision === "approved" ? "confirmed" : "rejected"} by {x.approver ?? "unknown"} · {formatDateTime(x.created_at)}
                    {x.carried && " (kept: only who may see it changed)"}
                    {x.comment && ` · “${x.comment}”`}
                  </li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
      </ol>
    </>
  );
}

function ProvenanceTab({ d }: { d: ItemDetail }) {
  const hidden = d.sources.filter((s) => !s.visible).length;
  if (!d.sources.length) return <EmptyState title="No sources" description="It was written by hand, without a note of where it comes from." />;
  return (
    <div className="flex flex-col gap-2">
      <p className="text-xs text-fg-muted">
        Past answers show what was said before. They don't prove that it is true.
        {hidden > 0 && ` ${hidden} source${hidden === 1 ? " is" : "s are"} not visible to you.`}
      </p>
      <ul className="flex flex-col gap-2">
        {d.sources.map((s) => (
          <li key={s.id} className="rounded-md border border-border p-2 text-sm">
            <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
              <Badge tone={s.visible ? "neutral" : "warning"}>{SOURCE_LABELS[s.type]}</Badge>
              <span className="font-mono">{s.label}</span>
              {s.via_item_id && <span>· from a merged statement</span>}
              {s.questionnaire && <span>· {s.questionnaire}</span>}
              {s.customer && <span>· {s.customer}</span>}
              {s.type === "historical_answer" && s.visible && <Badge tone="warning">Not verified</Badge>}
            </div>
            {s.question && <p className="mt-1 text-xs text-fg-muted">Q: {s.question}</p>}
            {s.text && <p className="mt-0.5 whitespace-pre-wrap text-fg">{s.text}</p>}
            {s.note && <p className="mt-0.5 text-fg">{s.note}</p>}
            {s.type === "live_answer" && s.questionnaire_id && (
              <Link className="text-xs text-accent underline" to={`/questionnaires/${s.questionnaire_id}`}>
                Open questionnaire
              </Link>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function RelationsTab({ d, session, onDone }: { d: ItemDetail; session: SessionInfo; onDone: () => void }) {
  const latest = d.latest!;
  const edit = knowledgeCan.edit(roles(session));
  const related = useQuery({ queryKey: [...KNOWLEDGE_KEY, "related", d.id, latest.statement], queryFn: () => knowledgeApi.related(latest.statement, d.id) });
  const hist = useQuery({ queryKey: [...KNOWLEDGE_KEY, "hist-conflicts", d.id], queryFn: () => knowledgeApi.historicalConflicts(d.id), enabled: !!session.person?.curation_access });
  const relate = useMutation({
    mutationFn: ({ other, kind }: { other: string; kind: string }) => knowledgeApi.relate(d.id, other, kind),
    onSuccess: onDone,
  });
  const withdraw = useMutation({ mutationFn: (id: string) => knowledgeApi.withdrawRelation(id), onSuccess: onDone });
  const consolidate = useMutation({ mutationFn: (other: string) => knowledgeApi.consolidate(d.id, [other], "Consolidated from the related list"), onSuccess: onDone });
  const confirmed = new Set(d.relations.map((r) => r.item.id));
  return (
    <div className="flex flex-col gap-4">
      <section aria-labelledby="rel-confirmed-h" className="flex flex-col gap-2">
        <h3 id="rel-confirmed-h" className="text-sm font-semibold text-fg">
          Linked statements
        </h3>
        {d.relations.length === 0 ? (
          <p className="text-sm text-fg-muted">None yet.</p>
        ) : (
          <ul className="flex flex-col gap-1">
            {d.relations.map((r) => (
              <li key={r.id} className="flex flex-col items-start gap-1.5 rounded-md border border-border p-2 text-sm">
                {r.item.visible ? (
                  <Link className="text-accent hover:underline" to={`/library?item=${r.item.id}`}>
                    {r.item.statement}
                  </Link>
                ) : (
                  <span className="text-fg-muted">A statement you can't see</span>
                )}
                <span className="flex w-full flex-wrap items-center gap-2 text-xs text-fg-muted">
                  <Badge tone={r.kind === "contradiction" ? "danger" : "neutral"}>{RELATION_LABELS[r.kind] ?? r.kind}</Badge>
                  {r.item.display_id}
                  <span>{[r.decided_by && `linked by ${r.decided_by}`, formatDate(r.created_at)].filter(Boolean).join(" · ")}</span>
                  {edit && (
                    <Button size="sm" variant="ghost" className="ml-auto" onClick={() => withdraw.mutate(r.id)}>
                      Remove link
                    </Button>
                  )}
                </span>
              </li>
            ))}
          </ul>
        )}
        {d.relations.some((r) => r.kind === "contradiction") && (
          <Alert tone="warning" title="These contradict each other">
            Neither is used in answers while both are approved for the same thing. Change or archive one, or say that they apply to different things.
          </Alert>
        )}
      </section>
      <section aria-labelledby="rel-similar-h" className="flex flex-col gap-2">
        <h3 id="rel-similar-h" className="text-sm font-semibold text-fg">
          Similar statements
        </h3>
        {(related.data?.items ?? []).filter((r) => !confirmed.has(r.id)).length === 0 && <p className="text-sm text-fg-muted">Nothing similar found.</p>}
        <ul className="flex flex-col gap-2">
          {(related.data?.items ?? [])
            .filter((r) => !confirmed.has(r.id))
            .map((r) => (
              <li key={r.id} className="rounded-md border border-border p-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={r.label === "potential_conflict" ? "warning" : "neutral"}>{RELATION_LABELS[r.label]}</Badge>
                  <Link className="font-mono text-xs text-accent underline" to={`/library?item=${r.id}`}>
                    {r.display_id}
                  </Link>
                  <Badge tone={STATUS_TONE[r.status]}>{STATUS_LABELS[r.status]}</Badge>
                </div>
                <p className="mt-1 text-fg">{r.statement}</p>
                {edit && (
                  <div className="mt-2 flex flex-wrap gap-1">
                    <Button size="sm" onClick={() => relate.mutate({ other: r.id, kind: "contradiction" })}>
                      They contradict
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => relate.mutate({ other: r.id, kind: "scope_difference" })}>
                      Different scope
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => relate.mutate({ other: r.id, kind: "historical_change" })}>
                      Changed over time
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => relate.mutate({ other: r.id, kind: "duplicate" })}>
                      Duplicate
                    </Button>
                    {d.status !== "archived" && r.status !== "archived" && (
                      <Button size="sm" variant="ghost" onClick={() => consolidate.mutate(r.id)} loading={consolidate.isPending}>
                        Merge into this one
                      </Button>
                    )}
                  </div>
                )}
              </li>
            ))}
        </ul>
        {(relate.error || consolidate.error || withdraw.error) && (
          <ErrorState title="Not recorded" error={relate.error ?? consolidate.error ?? withdraw.error} saved="nothing" />
        )}
      </section>
      {(hist.data?.items.length ?? 0) > 0 && (
        <section aria-labelledby="rel-hist-h" className="flex flex-col gap-1">
          <h3 id="rel-hist-h" className="text-sm font-semibold text-fg">
            Past answers that disagree
          </h3>
          <p className="text-xs text-fg-muted">Found when this statement was suggested.</p>
          <ul className="list-disc pl-5 text-sm text-fg">
            {hist.data!.items.map((h, i) => (
              <li key={i}>
                {RELATION_LABELS[h.kind] ?? h.kind.replace(/_/g, " ")}: {h.detail}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function UsageTab({ d, session, onDone }: { d: ItemDetail; session: SessionInfo; onDone: () => void }) {
  const revoke = useMutation({ mutationFn: (id: string) => knowledgeApi.revokeGrant(id), onSuccess: onDone });
  return (
    <div className="flex flex-col gap-4">
      <section aria-labelledby="usage-h">
        <h3 id="usage-h" className="mb-1 text-sm font-semibold text-fg">
          Used in approved answers
        </h3>
                {d.usage.length === 0 ? (
          <p className="text-sm text-fg-muted">Not used yet.</p>
        ) : (
          <ul className="flex flex-col gap-1 text-sm">
            {d.usage.map((u) => (
              <li key={u.answer_version_id}>
                <Link className="text-accent underline" to={`/questionnaires/${u.questionnaire_id}?q=${u.question_id}`}>
                  {u.question}
                </Link>{" "}
                <span className="text-fg-muted">
                  · {u.questionnaire}
                  {u.customer ? ` · ${u.customer}` : ""} · {formatDate(u.at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-labelledby="grants-h">
        <h3 id="grants-h" className="mb-1 text-sm font-semibold text-fg">
          Allowed for single questionnaires
        </h3>
        <p className="mb-2 text-xs text-fg-muted">For statements shared case by case.</p>
        {d.grants.length === 0 ? (
          <p className="text-sm text-fg-muted">None.</p>
        ) : (
          <ul className="flex flex-col gap-1 text-sm">
            {d.grants.map((g) => (
              <li key={g.id} className="flex flex-wrap items-center gap-2">
                <span>{g.questionnaire}</span>
                {g.reason && <span className="text-fg-muted">· {g.reason}</span>}
                {knowledgeCan.suspend(roles(session)) && (
                  <Button size="sm" variant="ghost" onClick={() => revoke.mutate(g.id)}>
                    Revoke
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function FlagsTab({ d, session, onDone }: { d: ItemDetail; session: SessionInfo; onDone: (d: ItemDetail) => void }) {
  const resolve = useMutation({ mutationFn: ({ id, r }: { id: string; r: string }) => knowledgeApi.resolveFlag(id, r), onSuccess: onDone });
  const allowed = knowledgeCan.approve(roles(session));
  if (!d.flags.length) return <p className="text-sm text-fg-muted">Nobody has flagged it.</p>;
  return (
    <ul className="flex flex-col gap-2">
      {d.flags.map((f) => (
        <li key={f.id} className="rounded-md border border-border p-2 text-sm">
          <div className="flex flex-wrap items-center gap-2 text-xs text-fg-muted">
            <Badge tone={f.resolved_at ? "neutral" : "warning"}>{FLAG_TRIGGER_LABELS[f.trigger] ?? f.trigger}</Badge>
            <span>
              by {f.opened_by ?? "unknown"} · {formatDateTime(f.opened_at)}
            </span>
            {f.resolved_at && (
              <span>
                · {f.resolution} by {f.resolved_by} · {formatDateTime(f.resolved_at)}
              </span>
            )}
          </div>
          {f.note && <p className="mt-1 whitespace-pre-wrap text-fg">{f.note}</p>}
          {!f.resolved_at && allowed && (
            <div className="mt-2 flex flex-wrap gap-1">
              <Button size="sm" onClick={() => resolve.mutate({ id: f.id, r: "verified" })} disabled={d.status !== "approved"}>
                Still true
              </Button>
              <Button size="sm" variant="ghost" onClick={() => resolve.mutate({ id: f.id, r: "suspended" })}>
                Suspend
              </Button>
              <Button size="sm" variant="ghost" onClick={() => resolve.mutate({ id: f.id, r: "dismissed" })}>
                Dismiss
              </Button>
            </div>
          )}
        </li>
      ))}
      {resolve.error && <ErrorState title="Not resolved" error={resolve.error} saved="nothing" />}
    </ul>
  );
}

function Detail({ id, session, onChanged }: { id: string; session: SessionInfo; onChanged: () => void }) {
  const qc = useQueryClient();
  const toast = useToast();
  const d = useQuery({ queryKey: [...KNOWLEDGE_KEY, "item", id], queryFn: () => knowledgeApi.get(id) });
  const [tab, setTab] = useState("overview");
  const [editing, setEditing] = useState(false);
  const [dialog, setDialog] = useState<null | "suspend" | "archive" | "flag" | "reinstate" | "verify" | "reactivate">(null);
  const put = (x: ItemDetail) => {
    qc.setQueryData([...KNOWLEDGE_KEY, "item", id], x);
    onChanged();
  };
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: [...KNOWLEDGE_KEY, "item", id] });
    onChanged();
  };
  const action = useMutation({
    mutationFn: ({ kind, reason }: { kind: NonNullable<typeof dialog>; reason: string }) => {
      if (kind === "suspend") return knowledgeApi.suspend(id, reason);
      if (kind === "archive") return knowledgeApi.archive(id, reason || undefined);
      if (kind === "reinstate") return knowledgeApi.reinstate(id, reason || undefined);
      if (kind === "reactivate") return knowledgeApi.reactivate(id, reason || undefined);
      if (kind === "verify") return knowledgeApi.verify(id, reason || undefined);
      return knowledgeApi.flag(id, "manual", reason || undefined);
    },
    onSuccess: (x, v) => {
      toast(`${x.display_id}: ${v.kind === "verify" ? "confirmed as still true" : v.kind === "flag" ? "flagged for review" : STATUS_LABELS[x.status].toLowerCase()}`);
      setDialog(null);
      put(x);
    },
  });
  const r = roles(session);
  const item = d.data;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey || !item) return;
      if (e.key === "e" && knowledgeCan.edit(r) && item.status !== "archived") {
        e.preventDefault();
        setEditing(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  if (d.isLoading) return <LoadingBlock label="Loading the statement" rows={6} />;
  if (d.error || !item) return <ErrorState title="Couldn't load this statement" error={d.error} onRetry={() => d.refetch()} />;
  const latest = item.revisions.find((x) => x.is_latest)!;
  const pending = item.approved_revision_id && item.latest_revision_id !== item.approved_revision_id;
  const shown = item.approved ?? item.latest!;
  const titles = {
    suspend: { t: "Suspend this statement", c: "Suspend", req: true, desc: "It is no longer used in answers. An approver can bring it back." },
    archive: { t: "Archive this statement", c: "Archive", req: false, desc: "It leaves the library but keeps its history. You can bring it back as a draft." },
    reinstate: { t: "Use this statement again", c: "Use again", req: false, desc: "This confirms that it is still true." },
    reactivate: { t: "Bring this statement back", c: "Bring back as draft", req: false, desc: "It needs approval again before it is used." },
    verify: { t: "Confirm it is still true", c: "Still true", req: false, desc: "The next review moves to the end of its review cycle." },
    flag: { t: "Flag as possibly wrong", c: "Flag", req: false, desc: "It is not used in answers until someone has checked it." },
  } as const;
  return (
    <article aria-label={`Statement ${item.display_id}`} className="flex flex-col gap-4">
      <header className="flex flex-col gap-2">
        <p className="text-lg font-medium whitespace-pre-wrap text-fg">{shown.statement}</p>
        <div className="flex flex-wrap items-center gap-2">
          {item.status !== "approved" && <Badge tone={STATUS_TONE[item.status]}>{STATUS_LABELS[item.status]}</Badge>}
          <DisclosureBadge level={shown.disclosure} />
          {item.status === "approved" && item.freshness.state !== "current" && <FreshnessTag f={item.freshness} />}
          {item.topic && <Badge>{item.topic}</Badge>}
          <span className="text-xs text-fg-muted">{[item.owner && `Owner: ${item.owner.name}`, item.display_id].filter(Boolean).join(" · ")}</span>
        </div>
        {item.status_reason && <p className="text-sm text-fg-muted">“{item.status_reason}”</p>}
        {item.consolidated_into && (
          <Alert tone="info">
            Merged into{" "}
            <Link className="underline" to={`/library?item=${item.consolidated_into.id}`}>
              {item.consolidated_into.display_id}
            </Link>
            .
          </Alert>
        )}
        {pending && (
          <Alert tone="info" title="A new version is waiting for approval">
            The current one stays in use until then.
            <DiffView before={item.approved!.statement} after={latest.statement} />
          </Alert>
        )}
        {item.status === "approved" && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {item.readiness.ready ? (
              <Badge tone="success" icon={<ShieldCheck size={12} />}>
                Used in answers
              </Badge>
            ) : (
              <Badge tone="warning" icon={<AlertTriangle size={12} />}>
                Not used in answers: {item.readiness.labels.join("; ")}
              </Badge>
            )}
            {item.readiness.blockers.includes("contradiction_unresolved") && tab !== "related" && (
              <Button size="sm" variant="ghost" onClick={() => setTab("related")}>
                See what contradicts it
              </Button>
            )}
            {item.readiness.conditions.length > 0 && <span className="text-xs text-fg-muted">Only when: {item.readiness.conditions.join("; ")}</span>}
          </div>
        )}
      </header>
      {item.status !== "archived" && (
        <section aria-label="Approvals" className="flex flex-col gap-2">
          <ApprovalRow d={item} kind="accuracy" session={session} onDone={put} />
          <ApprovalRow d={item} kind="disclosure" session={session} onDone={put} />
          {(item.separation.required_always || item.separation.required_for.includes(latest.disclosure)) && (
            <p className="text-xs text-fg-muted">Two different people have to confirm these.</p>
          )}
        </section>
      )}
      <div className="flex flex-wrap gap-2">
        {knowledgeCan.edit(r) && item.status !== "archived" && (
          <Button size="sm" icon={<Pencil size={14} aria-hidden="true" />} onClick={() => setEditing(true)}>
            Change <KeyboardHint keys={["e"]} />
          </Button>
        )}
        {knowledgeCan.approve(r) && item.status === "approved" && (
          <Button size="sm" icon={<RotateCcw size={14} aria-hidden="true" />} onClick={() => setDialog("verify")}>
            Still true
          </Button>
        )}
        {knowledgeCan.suspend(r) && item.status === "approved" && (
          <Button size="sm" icon={<Pause size={14} aria-hidden="true" />} onClick={() => setDialog("suspend")}>
            Suspend
          </Button>
        )}
        {knowledgeCan.approve(r) && item.status === "suspended" && (
          <Button size="sm" icon={<Play size={14} aria-hidden="true" />} onClick={() => setDialog("reinstate")}>
            Use again
          </Button>
        )}
        {knowledgeCan.suspend(r) && item.status !== "archived" && (
          <Button size="sm" variant="ghost" icon={<Flag size={14} aria-hidden="true" />} onClick={() => setDialog("flag")}>
            Flag as possibly wrong
          </Button>
        )}
        {knowledgeCan.retire(r) && item.status !== "archived" && (
          <Button size="sm" variant="ghost" icon={<X size={14} aria-hidden="true" />} onClick={() => setDialog("archive")}>
            Archive
          </Button>
        )}
        {knowledgeCan.retire(r) && (item.status === "archived" || item.status === "rejected") && (
          <Button size="sm" variant="ghost" onClick={() => setDialog("reactivate")}>
            Bring back
          </Button>
        )}
      </div>
      <Tabs
        label="About this statement"
        value={tab}
        onChange={setTab}
        items={[
          { id: "overview", label: "Details" },
          { id: "revisions", label: `Versions (${item.revisions.length})` },
          { id: "provenance", label: counted("Sources", item.sources.length) },
          { id: "related", label: "Related" },
          { id: "usage", label: counted("Used in", item.usage.length) },
          { id: "flags", label: counted("Flags", item.flags.filter((f) => !f.resolved_at).length) },
        ]}
      >
        <div className="pt-3">
          {tab === "overview" && (
            <div className="flex flex-col gap-4">
              <Overview d={item} session={session} onDone={put} />
              {can.manageAi(session) && item.status === "approved" && <AiAccessLine kind="knowledge_item" id={item.id} title="this statement" />}
            </div>
          )}
          {tab === "revisions" && <RevisionsTab d={item} />}
          {tab === "provenance" && <ProvenanceTab d={item} />}
          {tab === "related" && <RelationsTab d={item} session={session} onDone={refresh} />}
          {tab === "usage" && <UsageTab d={item} session={session} onDone={refresh} />}
          {tab === "flags" && <FlagsTab d={item} session={session} onDone={put} />}
        </div>
      </Tabs>
      <ItemEditor open={editing} onOpenChange={setEditing} item={item} onSaved={put} session={session} />
      {dialog && (
        <ReasonDialog
          open
          onOpenChange={(o) => !o && setDialog(null)}
          title={titles[dialog].t}
          description={titles[dialog].desc}
          required={titles[dialog].req}
          confirm={titles[dialog].c}
          pending={action.isPending}
          error={action.error}
          onConfirm={(reason) => action.mutate({ kind: dialog, reason })}
        />
      )}
    </article>
  );
}

// --- Page -----------------------------------------------------------------------------------------

type View = "all" | "approved" | "waiting" | "overdue" | "flagged" | "contradicting" | "suspended" | "archived";
/** Views are the work to do here, with how much of it there is. */
const VIEWS: { id: View; label: string; params: Partial<ListParams>; count: (s: Summary) => number }[] = [
  { id: "all", label: "All", params: {}, count: (s) => s.by_status.draft + s.by_status.approved + s.by_status.suspended + s.by_status.rejected },
  { id: "waiting", label: "Waiting for approval", params: { awaiting_approval: true }, count: (s) => s.by_status.draft + s.pending_revisions },
  { id: "flagged", label: "Possibly wrong", params: { flagged: true }, count: (s) => s.flagged },
  { id: "contradicting", label: "Contradicting", params: { contradicting: true }, count: (s) => s.contradicting },
  { id: "overdue", label: "Review overdue", params: { status: ["approved"], freshness: "stale", sort: "stale" }, count: (s) => s.approved_stale },
  { id: "approved", label: "Approved", params: { status: ["approved"] }, count: (s) => s.by_status.approved },
  { id: "suspended", label: "Suspended", params: { status: ["suspended"] }, count: (s) => s.by_status.suspended },
  { id: "archived", label: "Archived", params: { status: ["archived"] }, count: (s) => s.by_status.archived },
];

export function CorpusPage({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [params, put] = useAddress();
  const asked = params.get("show");
  const view: View = VIEWS.some((v) => v.id === asked) ? (asked as View) : "all";
  const setView = (v: View) => put({ show: v === "all" ? null : v });
  const debounced = params.get("q") ?? "";
  const [search, setSearch] = useTyped(debounced, (v) => put({ q: v.trim() }), 250);
  const disclosure = (params.get("sharing") ?? "") as Disclosure | "";
  const setDisclosure = (v: Disclosure | "") => put({ sharing: v });
  const creating = params.get("new") === "1";
  const setCreating = (on: boolean) => put({ new: on ? "1" : null });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkDialog, setBulkDialog] = useState<null | "suspend" | "archive" | "verify">(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const active = params.get("item");
  // The router applies URL changes in a transition, so a key pressed right after j/k could still see the
  // previous render's item. The ref is updated synchronously and is what the keyboard handler reads.
  const activeRef = useRef(active);
  activeRef.current = active;
  const setActive = (id: string | null) => {
    activeRef.current = id;
    put({ item: id });
  };
  const r = roles(session);
  const listParams: ListParams = {
    ...VIEWS.find((v) => v.id === view)!.params,
    q: debounced || undefined,
    disclosure: disclosure ? [disclosure] : undefined,
  };
  listParams.sort = debounced ? "relevance" : (listParams.sort ?? "updated");
  const list = useQuery({ queryKey: [...KNOWLEDGE_KEY, "list", listParams], queryFn: () => knowledgeApi.list(listParams), enabled: knowledgeCan.read(r) });
  const summary = useQuery({ queryKey: [...KNOWLEDGE_KEY, "summary"], queryFn: knowledgeApi.summary, enabled: knowledgeCan.read(r) });
  const items = useMemo(() => list.data?.items ?? [], [list.data]);
  // The first load keeps a linked item even when the default view doesn't list it (e.g. archived). After
  // a filter or search change, the active item follows the list so keys act on what is on screen.
  const filterKey = JSON.stringify(listParams);
  const lastKey = useRef<string | null>(null);
  useEffect(() => {
    if (!list.data) return;
    const changed = lastKey.current !== null && lastKey.current !== filterKey;
    lastKey.current = filterKey;
    if (!items.length) return;
    if (!active || (changed && !items.some((i) => i.id === active))) setActive(items[0]!.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list.data]);
  useEffect(() => {
    setSelected((s) => {
      const visible = new Set(items.map((i) => i.id));
      const kept = [...s].filter((x) => visible.has(x));
      return kept.length === s.size ? s : new Set(kept);
    });
  }, [items]);
  const refresh = () => void qc.invalidateQueries({ queryKey: [...KNOWLEDGE_KEY] });
  const bulk = useMutation({
    mutationFn: ({ action, reason }: { action: "suspend" | "archive" | "verify"; reason: string }) => knowledgeApi.bulk([...selected], action, reason || undefined),
    onSuccess: (x) => {
      toast(`${x.done.length} done` + (x.skipped.length ? `, ${x.skipped.length} skipped: ${[...new Set(x.skipped.map((s) => s.message))].join(" ")}` : ""));
      setSelected(new Set());
      setBulkDialog(null);
      refresh();
    },
  });
  const addAccepted = useMutation({
    mutationFn: knowledgeApi.fromAccepted,
    onError: (e) => toast(e instanceof Error ? e.message : String(e), "danger"),
    onSuccess: ({ created }) => {
      toast(`${plural(created, "draft")} added`);
      refresh();
      setView("waiting");
    },
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "/" && !isTyping(e.target)) {
        e.preventDefault();
        searchRef.current?.focus();
        return;
      }
      if (isTyping(e.target) || e.metaKey || e.ctrlKey || e.altKey) return;
      const cur = activeRef.current;
      const i = items.findIndex((x) => x.id === cur);
      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        const n = items[Math.min(items.length - 1, i + 1)];
        if (n) setActive(n.id);
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = items[Math.max(0, i - 1)];
        if (n) setActive(n.id);
      } else if (e.key === "x" && cur) {
        setSelected((s) => {
          const n = new Set(s);
          if (n.has(cur)) n.delete(cur);
          else n.add(cur);
          return n;
        });
      } else if (e.key === "n" && knowledgeCan.edit(r)) {
        e.preventDefault();
        setCreating(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  useEffect(() => {
    listRef.current?.querySelector(`[data-id="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  if (!knowledgeCan.read(r)) return <PermissionDenied what="the answer library" />;
  const s = summary.data;
  const narrowed = !!(debounced || disclosure || view !== "all");
  const edit = knowledgeCan.edit(r);
  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="Answer library"
        description="What you can tell customers, who confirmed it, and who may see it."
        actions={
          edit && (
            <Button icon={<Plus size={14} aria-hidden="true" />} onClick={() => setCreating(true)}>
              New statement <KeyboardHint keys={["n"]} />
            </Button>
          )
        }
      />
      {edit && !!s?.accepted_unadded && (
        <Alert
          tone="info"
          title={`${plural(s.accepted_unadded, "suggestion")} accepted earlier ${s.accepted_unadded === 1 ? "is" : "are"} not in the library yet`}
          action={
            <Button size="sm" loading={addAccepted.isPending} onClick={() => addAccepted.mutate()}>
              Add as drafts
            </Button>
          }
        >
          They still need to be confirmed as accurate and OK to share.
        </Alert>
      )}
      {(items.length > 0 || narrowed) && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
          <div role="group" aria-label="Show" className="flex flex-wrap gap-1">
            {VIEWS.filter((v) => v.id === "all" || v.id === view || (s && v.count(s) > 0)).map((v) => (
              <button
                key={v.id}
                type="button"
                aria-pressed={v.id === view}
                onClick={() => setView(v.id)}
                className={cn("inline-flex h-8 items-center gap-1.5 rounded-md px-2.5 text-sm", v.id === view ? "bg-accent-subtle font-medium text-accent" : "text-fg-muted hover:bg-surface-sunken hover:text-fg")}
              >
                {v.label} {s && <span className="text-xs tabular-nums">{formatNumber(v.count(s))}</span>}
              </button>
            ))}
          </div>
          <div className="flex flex-1 basis-80 items-center gap-2 xl:justify-end">
            <div className="relative w-full min-w-44 xl:max-w-72">
              <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-fg-muted" aria-hidden="true" />
              <Input ref={searchRef} type="search" aria-label="Search the library" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search, or press /" className="h-8 pl-8" />
            </div>
            <div className="w-40 shrink-0">
              <Select aria-label="Who may see it" value={disclosure} onChange={(e) => setDisclosure(e.target.value as Disclosure | "")} className="h-8 text-sm">
                <option value="">Any audience</option>
                {(Object.keys(DISCLOSURE_LABELS) as Disclosure[]).map((d) => (
                  <option key={d} value={d}>
                    {DISCLOSURE_LABELS[d]}
                  </option>
                ))}
              </Select>
            </div>
          </div>
        </div>
      )}
      {selected.size > 0 && (
        <div role="group" aria-label="Selected statements" className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-surface-sunken p-2">
          <span className="text-sm text-fg">{selected.size} selected</span>
          {knowledgeCan.approve(r) && (
            <Button size="sm" onClick={() => setBulkDialog("verify")}>
              Still true
            </Button>
          )}
          {knowledgeCan.suspend(r) && (
            <Button size="sm" onClick={() => setBulkDialog("suspend")}>
              Suspend
            </Button>
          )}
          {knowledgeCan.retire(r) && (
            <Button size="sm" variant="ghost" onClick={() => setBulkDialog("archive")}>
              Archive
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())}>
            Clear
          </Button>
        </div>
      )}
      {list.error && <ErrorState title="Couldn't load the library" error={list.error} onRetry={() => list.refetch()} />}
      {list.isLoading && <LoadingBlock label="Loading the library" rows={6} />}
      {list.data &&
        items.length === 0 &&
        (narrowed ? (
          <EmptyState
            title={debounced || disclosure ? "Nothing matches" : "Nothing here"}
            description={debounced ? "Past answers may still have it." : "Everything in this view has been dealt with."}
            action={
              debounced && can.readHistory(session) ? (
                <Link className={buttonClass()} to={`/past-answers?q=${encodeURIComponent(debounced)}`}>
                  Search past answers
                </Link>
              ) : view !== "all" ? (
                <Button onClick={() => setView("all")}>Show all statements</Button>
              ) : undefined
            }
          />
        ) : (
          <EmptyState
            title="Your answer library is empty"
            description="Build it from the answers you have already given, or write statements yourself. Nothing is added automatically."
            action={
              <span className="flex flex-wrap justify-center gap-2">
                {can.readHistory(session) && (
                  <Link className={buttonClass("primary")} to="/review">
                    Build from past answers
                  </Link>
                )}
                {edit && <Button onClick={() => setCreating(true)}>New statement</Button>}
              </span>
            }
          />
        ))}
      {items.length > 0 && (
        <div className="grid gap-4 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)] xl:grid-cols-[minmax(0,26rem)_minmax(0,1fr)]">
          <div className="flex flex-col gap-1">
            <p className="text-xs text-fg-muted" aria-live="polite">
              {plural(list.data!.total, "statement")}
              {list.data!.total > items.length ? `, the first ${items.length} shown. Search to narrow it down.` : ""}
            </p>
            <ul ref={listRef} aria-label="Statements" className="flex max-h-[70vh] flex-col gap-1 overflow-y-auto pr-1">
              {items.map((it) => (
                <Row
                  key={it.id}
                  it={it}
                  active={it.id === active}
                  selected={selected.has(it.id)}
                  onSelect={(v) =>
                    setSelected((s0) => {
                      const n = new Set(s0);
                      if (v) n.add(it.id);
                      else n.delete(it.id);
                      return n;
                    })
                  }
                  onOpen={() => setActive(it.id)}
                />
              ))}
            </ul>
          </div>
          <div className="min-w-0">{active && <Detail key={active} id={active} session={session} onChanged={refresh} />}</div>
        </div>
      )}
      <ItemEditor
        open={creating}
        onOpenChange={setCreating}
        session={session}
        onSaved={(d) => {
          refresh();
          setActive(d.id);
        }}
      />
      {bulkDialog && (
        <ReasonDialog
          open
          onOpenChange={(o) => !o && setBulkDialog(null)}
          title={bulkDialog === "verify" ? `Confirm that ${plural(selected.size, "statement is", "statements are")} still true` : `${bulkDialog === "suspend" ? "Suspend" : "Archive"} ${plural(selected.size, "statement")}`}
          description={
            bulkDialog === "verify"
              ? "Their next review moves to the end of their review cycle. Statements that aren't approved are skipped."
              : bulkDialog === "suspend"
                ? "They are no longer used in answers. Statements that aren't approved are skipped."
                : "They leave the library but keep their history. You can bring them back."
          }
          required={bulkDialog === "suspend"}
          confirm={bulkDialog === "verify" ? "Still true" : bulkDialog === "suspend" ? "Suspend" : "Archive"}
          pending={bulk.isPending}
          error={bulk.error}
          onConfirm={(reason) => bulk.mutate({ action: bulkDialog, reason })}
        />
      )}
    </div>
  );
}

function Row({
  it,
  active,
  selected,
  onSelect,
  onOpen,
}: {
  it: ItemSummary;
  active: boolean;
  selected: boolean;
  onSelect: (v: boolean) => void;
  onOpen: () => void;
}) {
  const state = standing(it);
  return (
    <li data-id={it.id}>
      <div className={`flex gap-2 rounded-md border p-2 ${active ? "border-accent bg-accent-subtle" : "border-border bg-surface hover:bg-surface-sunken"}`}>
        <input
          type="checkbox"
          aria-label={`Select “${it.statement.slice(0, 80)}”`}
          className="mt-1 h-4 w-4 accent-[var(--sqp-accent)]"
          checked={selected}
          onChange={(e) => onSelect(e.target.checked)}
        />
        <button type="button" onClick={onOpen} aria-current={active} className="flex min-w-0 flex-1 flex-col items-start gap-1.5 text-left">
          <span className="line-clamp-2 text-sm text-fg">{it.statement}</span>
          <span className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 text-xs text-fg-muted">
            <Badge tone={state.tone}>{state.label}</Badge>
            {it.pending_statement && <Badge tone="info">New version waiting</Badge>}
            {it.status === "draft" && (it.approvals.accuracy !== it.approvals.disclosure) && <span>{it.approvals.accuracy ? "Confirmed as accurate" : "Confirmed as OK to share"}</span>}
            {it.topic && <span className="truncate">{it.topic}</span>}
          </span>
        </button>
      </div>
    </li>
  );
}
