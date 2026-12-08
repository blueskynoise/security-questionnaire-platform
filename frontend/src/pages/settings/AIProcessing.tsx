import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleSlash, PauseCircle, Plus } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock, PermissionDenied } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, type SessionInfo } from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import { AI_KEY, aiAdminApi, usd, type AdminDestination, type AISettings } from "../../lib/generation";
import { hasRole } from "../../lib/session";

const MODE_LABEL: Record<string, string> = {
  disabled: "Disabled: nothing is sent to external AI providers",
  explicit_records: "Explicit records: only individually authorized records",
  authorized_sources: "Authorized sources: records from authorized sources, minus holds and restrictions",
};

function errMsg(e: unknown): string | null {
  return e instanceof ApiError ? e.message : e ? String(e) : null;
}

/** Runs a mutation that the server may answer with "expansion_requires_confirmation"; the person then
 *  confirms explicitly and it is sent again with confirm=true. */
function useConfirmable<T>(fn: (confirm: boolean) => Promise<T>, onDone: (r: T) => void) {
  const [pending, setPending] = useState<string | null>(null);
  const m = useMutation({
    mutationFn: (confirm: boolean) => fn(confirm),
    onSuccess: (r) => {
      setPending(null);
      onDone(r);
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "expansion_requires_confirmation") setPending(e.message);
    },
  });
  const error = m.error instanceof ApiError && m.error.code === "expansion_requires_confirmation" ? null : m.error;
  return { m, pending, setPending, error };
}

export function AIProcessingPage({ session }: { session: SessionInfo }) {
  const allowed = hasRole(session, "admin", "compliance") && !!session.person?.processing_access;
  const isAdmin = hasRole(session, "admin");
  const status = useQuery({ queryKey: [...AI_KEY, "status"], queryFn: aiAdminApi.status, enabled: allowed });
  const policy = useQuery({ queryKey: [...AI_KEY, "policy"], queryFn: aiAdminApi.policy, enabled: allowed });
  if (!allowed) return <PermissionDenied what="AI processing (needs the processing grant)" />;
  if (status.isLoading || policy.isLoading) return <LoadingBlock label="Loading AI processing" rows={6} />;
  if (status.error) return <ErrorState title="Couldn't load AI processing" error={status.error} onRetry={() => status.refetch()} />;
  if (policy.error) return <ErrorState title="Couldn't load the processing policy" error={policy.error} onRetry={() => policy.refetch()} />;
  const s = status.data!;
  const p = policy.data!;
  return (
    <div className="flex max-w-5xl flex-col gap-8">
      <Alert tone="info">
        A configured credential only means the server holds a key. Nothing is sent to a provider unless the processing policy authorizes the provider, its exact
        configuration and the workload, the data is authorized, and a spending limit is set. Credentials are set as server environment variables and are never shown here.
      </Alert>
      <PolicySection status={s} policy={p} isAdmin={isAdmin} />
      <ProvidersSection status={s} canManage={isAdmin} />
      <DataSection />
      <LimitsSection status={s} canManage={isAdmin} />
      <HoldsSection />
      <ActivitySection />
      <ScenarioFiles />
    </div>
  );
}

function Section({ title, description, children, actions }: { title: string; description?: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3" aria-label={title}>
      <div className="flex flex-wrap items-end gap-2 border-b border-border pb-1">
        <div>
          <h2 className="text-base font-semibold text-fg">{title}</h2>
          {description && <p className="text-sm text-fg-muted">{description}</p>}
        </div>
        <div className="ml-auto flex gap-2">{actions}</div>
      </div>
      {children}
    </section>
  );
}

// --- Policy ---------------------------------------------------------------------------------------------

function PolicySection({ status, policy, isAdmin }: { status: import("../../lib/generation").AIStatus; policy: import("../../lib/generation").PolicyResponse; isAdmin: boolean }) {
  const qc = useQueryClient();
  const toast = useToast();
  const cur = policy.current;
  const [mode, setMode] = useState(cur?.mode ?? "disabled");
  const [grants, setGrants] = useState<Record<string, boolean>>({});
  const [note, setNote] = useState("");
  const [suspendOpen, setSuspendOpen] = useState(false);
  useEffect(() => {
    setMode(cur?.mode ?? "disabled");
    setGrants(Object.fromEntries(status.destinations.map((d) => [d.id, d.authorized_workloads.includes("generation")])));
  }, [cur?.version, cur?.mode, status.destinations]);
  const refresh = () => void qc.invalidateQueries({ queryKey: [...AI_KEY] });
  const propose = useConfirmable(
    (confirm) =>
      aiAdminApi.proposePolicy({
        mode,
        sensitivity: cur?.sensitivity,
        identifiers: cur?.identifiers,
        dual_approval: cur?.dual_approval ?? false,
        // Keep other workloads a destination already has; toggle only generation.
        destinations: Object.fromEntries(
          status.destinations
            .map((d) => {
              const others = d.authorized_workloads.filter((w) => w !== "generation");
              return [d.id, grants[d.id] ? [...others, "generation"] : others] as const;
            })
            .filter(([, w]) => w.length > 0),
        ),
        note: note || null,
        confirm_expansion: confirm,
      }),
    (r) => {
      refresh();
      setNote("");
      toast(r.status === "pending" ? "Policy proposed; a second person must approve it." : "Policy updated.");
    },
  );
  const decide = useMutation({
    mutationFn: ({ v, ok }: { v: number; ok: boolean }) => (ok ? aiAdminApi.approvePolicy(v) : aiAdminApi.rejectPolicy(v)),
    onSuccess: refresh,
  });
  const suspend = useMutation({
    mutationFn: () => aiAdminApi.suspend(note || "Suspended from AI processing settings"),
    onSuccess: () => {
      setSuspendOpen(false);
      refresh();
      toast("External AI processing suspended.");
    },
  });
  const pending = policy.versions.filter((v) => v.status === "pending");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    propose.m.mutate(false);
  };
  return (
    <Section
      title="Processing policy"
      description="Which providers may receive data, for which work. Restricting takes effect at once; expanding is confirmed explicitly."
      actions={
        policy.effective_mode !== "disabled" && (
          <Button size="sm" variant="danger" icon={<PauseCircle size={14} aria-hidden="true" />} onClick={() => setSuspendOpen(true)}>
            Suspend all AI processing
          </Button>
        )
      }
    >
      <p className="text-sm">
        Current: <strong>{MODE_LABEL[policy.effective_mode] ?? policy.effective_mode}</strong>
        {cur && <span className="text-fg-muted"> · version {cur.version}{cur.effective_at ? `, since ${formatDateTime(cur.effective_at)}` : ""}</span>}
      </p>
      {pending.map((v) => (
        <Alert key={v.version} tone="warning" title={`Version ${v.version} is waiting for approval`}>
          <p>
            Mode {v.mode}; {Object.keys(v.destinations ?? {}).length} provider(s). {v.note}
          </p>
          <div className="mt-2 flex gap-2">
            <Button size="sm" onClick={() => decide.mutate({ v: v.version, ok: true })} loading={decide.isPending}>
              Approve
            </Button>
            <Button size="sm" variant="ghost" onClick={() => decide.mutate({ v: v.version, ok: false })}>
              Reject
            </Button>
          </div>
        </Alert>
      ))}
      {decide.error && <Alert tone="danger">{errMsg(decide.error)}</Alert>}
      <form onSubmit={submit} className="flex flex-col gap-3 rounded-md border border-border p-3">
        <Field label="Mode">
          <Select value={mode} onChange={(e) => setMode(e.target.value)}>
            {Object.entries(MODE_LABEL).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </Select>
        </Field>
        <fieldset className="flex flex-col gap-1">
          <legend className="mb-1 text-xs font-medium text-fg-muted">Providers authorized for answer drafting (generation)</legend>
          {status.destinations.length === 0 && <p className="text-sm text-fg-muted">Add a provider below first.</p>}
          {status.destinations.map((d) => (
            <Checkbox key={d.id} checked={!!grants[d.id]} onChange={(e) => setGrants((g) => ({ ...g, [d.id]: e.target.checked }))} label={`${d.name} · ${d.model}${d.authorization_lapsed ? " (configuration changed: re-authorize)" : ""}`} />
          ))}
        </fieldset>
        <Field label="Note (recorded in the history)">
          <Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} />
        </Field>
        {propose.error && <Alert tone="danger">{errMsg(propose.error)}</Alert>}
        <div>
          <Button type="submit" variant="primary" loading={propose.m.isPending}>
            Save policy
          </Button>
        </div>
      </form>
      <ConfirmExpansion c={propose} />
      <details className="text-sm">
        <summary className="cursor-pointer text-fg-muted">Policy history ({policy.versions.length})</summary>
        <ol className="mt-2 flex flex-col gap-1">
          {policy.versions.map((v) => (
            <li key={v.version} className="flex flex-wrap gap-2 text-xs">
              <span className="font-medium">v{v.version}</span>
              <Badge tone={v.status === "active" ? "success" : v.status === "pending" ? "warning" : "neutral"}>{v.status}</Badge>
              <span>{v.mode}</span>
              <span className="text-fg-muted">{v.change}</span>
              <span className="text-fg-muted">{formatDateTime(v.created_at)}</span>
              {v.note && <span className="text-fg-muted">“{v.note}”</span>}
            </li>
          ))}
        </ol>
      </details>
      <Dialog open={suspendOpen} onOpenChange={setSuspendOpen} title="Suspend all external AI processing?">
        <p className="text-sm">
          Every request is refused from now on, including runs in progress. Manual answering keeps working. Re-enabling needs a new policy version{isAdmin ? "" : " approved by an administrator or compliance"}.
        </p>
        {suspend.error && <Alert tone="danger">{errMsg(suspend.error)}</Alert>}
        <div className="mt-3 flex justify-end gap-2">
          <Button onClick={() => setSuspendOpen(false)}>Keep running</Button>
          <Button variant="danger" onClick={() => suspend.mutate()} loading={suspend.isPending}>
            Suspend
          </Button>
        </div>
      </Dialog>
    </Section>
  );
}

function ConfirmExpansion({ c }: { c: ReturnType<typeof useConfirmable<unknown>> | { m: { mutate: (v: boolean) => void; isPending: boolean }; pending: string | null; setPending: (v: string | null) => void } }) {
  return (
    <Dialog open={!!c.pending} onOpenChange={(o) => !o && c.setPending(null)} title="Confirm: this expands external AI processing">
      <p className="text-sm">{c.pending}</p>
      <div className="mt-3 flex justify-end gap-2">
        <Button onClick={() => c.setPending(null)}>Cancel</Button>
        <Button variant="primary" onClick={() => c.m.mutate(true)} loading={c.m.isPending}>
          Confirm
        </Button>
      </div>
    </Dialog>
  );
}

// --- Providers ------------------------------------------------------------------------------------------

function ProvidersSection({ status, canManage }: { status: import("../../lib/generation").AIStatus; canManage: boolean }) {
  const [editing, setEditing] = useState<AdminDestination | "new" | null>(null);
  return (
    <Section
      title="Providers and models"
      description="Changing a provider's model or credential reference lapses its authorization until the policy authorizes it again."
      actions={
        canManage && (
          <Button size="sm" icon={<Plus size={14} aria-hidden="true" />} onClick={() => setEditing("new")}>
            Add provider
          </Button>
        )
      }
    >
      {status.destinations.length === 0 && <p className="text-sm text-fg-muted">No provider configured. AI drafting is unavailable; manual answering works as usual.</p>}
      <ul className="flex flex-col gap-2">
        {status.destinations.map((d) => (
          <li key={d.id} className="rounded-md border border-border p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-fg">{d.name}</span>
              <span className="text-fg-muted">
                {d.provider} · {d.model}
              </span>
              <Badge tone={d.status === "enabled" ? "neutral" : "warning"}>{d.status}</Badge>
              {d.credential_configured ? (
                <Badge tone="success" icon={<CheckCircle2 size={12} aria-hidden="true" />}>Credential configured</Badge>
              ) : (
                <Badge tone="warning" icon={<CircleSlash size={12} aria-hidden="true" />}>Credential not configured</Badge>
              )}
              {d.authorized_workloads.length ? (
                <Badge tone="success">Authorized: {d.authorized_workloads.join(", ")}</Badge>
              ) : (
                <Badge tone="warning">{d.authorization_lapsed ? "Authorization lapsed" : "Not authorized"}</Badge>
              )}
              {!d.price_known && <Badge tone="danger">Unknown price</Badge>}
              {canManage && (
                <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setEditing(d)}>
                  Edit
                </Button>
              )}
            </div>
            {d.credential_ref && <p className="mt-1 text-xs text-fg-muted">Credential reference: {d.credential_ref} (the variable's name, not its value)</p>}
            {d.generation_blocking.length > 0 ? (
              <ul className="mt-1 list-disc pl-4 text-xs text-warning">
                {d.generation_blocking.map((b) => (
                  <li key={b.code}>{b.message}</li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-xs text-success">Ready for answer drafting.</p>
            )}
          </li>
        ))}
      </ul>
      <details className="text-sm">
        <summary className="cursor-pointer text-fg-muted">List prices used for estimates</summary>
        <table className="mt-2 text-xs">
          <thead>
            <tr className="text-left text-fg-muted">
              <th className="pr-4">Model</th>
              <th className="pr-4">Input / million tokens</th>
              <th>Output / million tokens</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(status.prices).map(([m, p]) => (
              <tr key={m}>
                <td className="pr-4 font-mono">{m}</td>
                <td className="pr-4">{usd(p.input_per_mtok)}</td>
                <td>{usd(p.output_per_mtok)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-1 text-xs text-fg-muted">Estimates only. The provider's own billing is authoritative.</p>
      </details>
      {editing && <DestinationDialog status={status} dest={editing === "new" ? null : editing} onClose={() => setEditing(null)} />}
    </Section>
  );
}

function DestinationDialog({ status, dest, onClose }: { status: import("../../lib/generation").AIStatus; dest: AdminDestination | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(dest?.name ?? "Anthropic");
  const [provider, setProvider] = useState(dest?.provider ?? status.providers[0] ?? "anthropic");
  const [model, setModel] = useState(dest?.model ?? status.selectable_models[0] ?? "");
  const [ref, setRef] = useState(dest?.credential_ref ?? "env:ANTHROPIC_API_KEY");
  const [enabled, setEnabled] = useState((dest?.status ?? "enabled") === "enabled");
  const save = useMutation({
    mutationFn: () =>
      aiAdminApi.saveDestination(dest?.id ?? null, {
        name,
        provider,
        model,
        credential_ref: provider === "deterministic" ? null : ref.trim() || null,
        status: enabled ? "enabled" : "disabled",
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: [...AI_KEY] });
      onClose();
    },
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={dest ? `Edit ${dest.name}` : "Add provider"}>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} required maxLength={200} />
        </Field>
        <Field label="Provider">
          <Select value={provider} onChange={(e) => setProvider(e.target.value)}>
            {status.providers.map((p) => (
              <option key={p} value={p}>
                {p === "deterministic" ? "deterministic (test only, no AI)" : p}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Model">
          <Select value={model} onChange={(e) => setModel(e.target.value)}>
            {status.selectable_models.map((m) => (
              <option key={m} value={m}>
                {m}
                {status.prices[m] ? ` · ${usd(status.prices[m]!.input_per_mtok)} / ${usd(status.prices[m]!.output_per_mtok)} per M tokens` : ""}
              </option>
            ))}
          </Select>
        </Field>
        {provider !== "deterministic" && (
          <Field label="Credential reference" hint="The name of a server environment variable: env:ANTHROPIC_API_KEY or env:SQP_AI_KEY_<NAME>. Never paste a key here.">
            <Input value={ref} onChange={(e) => setRef(e.target.value)} pattern="env:[A-Z0-9_]+" autoComplete="off" spellCheck={false} />
          </Field>
        )}
        <Checkbox checked={enabled} onChange={(e) => setEnabled(e.target.checked)} label="Enabled" />
        {save.error && <Alert tone="danger">{errMsg(save.error)}</Alert>}
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={save.isPending}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

// --- Data authorization -------------------------------------------------------------------------------

function DataSection() {
  const toast = useToast();
  const qc = useQueryClient();
  const done = (r: { authorized: number; already: number; not_externally_disclosable?: number }) => {
    void qc.invalidateQueries({ queryKey: [...AI_KEY] });
    const skipped = r.not_externally_disclosable ? ` ${r.not_externally_disclosable} internal, restricted or undecided items were left out.` : "";
    toast(`Authorized ${r.authorized}; ${r.already} already authorized.${skipped}`);
  };
  const live = useConfirmable((c) => aiAdminApi.bulkSources("questionnaire", ["generation"], c), done);
  const batches = useConfirmable((c) => aiAdminApi.bulkSources("import_batch", ["generation"], c), done);
  const knowledge = useConfirmable((c) => aiAdminApi.bulkKnowledge(c), done);
  return (
    <Section
      title="Data that may be sent"
      description="In “authorized sources” mode, records from authorized sources may be sent unless a hold, a restriction or a sensitivity flag withholds them. Bulk actions apply to what exists now; later imports need authorizing too."
    >
      <div className="grid gap-3 sm:grid-cols-3">
        <BulkCard title="Live questionnaires" text="The questions being answered." c={live} />
        <BulkCard title="Historical import batches" text="The sources approved knowledge was drawn from." c={batches} />
        <BulkCard title="Approved knowledge" text="Each approved statement's current revision and its lineage (explicit-records mode)." c={knowledge} />
      </div>
      <p className="text-xs text-fg-muted">
        To exclude something, place a hold (below), restrict a record, or revoke a source. Holds and restrictions always win over authorization.
      </p>
    </Section>
  );
}

function BulkCard({ title, text, c }: { title: string; text: string; c: { m: { mutate: (v: boolean) => void; isPending: boolean }; pending: string | null; setPending: (v: string | null) => void; error: unknown } }) {
  return (
    <div className="flex flex-col gap-2 rounded-md border border-border p-3 text-sm">
      <h3 className="font-medium text-fg">{title}</h3>
      <p className="text-xs text-fg-muted">{text}</p>
      {c.error ? <Alert tone="danger">{errMsg(c.error)}</Alert> : null}
      <div className="mt-auto">
        <Button size="sm" onClick={() => c.m.mutate(false)} loading={c.m.isPending}>
          Authorize all for drafting
        </Button>
      </div>
      <ConfirmExpansion c={c} />
    </div>
  );
}

// --- Limits ---------------------------------------------------------------------------------------------

function LimitsSection({ status, canManage }: { status: import("../../lib/generation").AIStatus; canManage: boolean }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [v, setV] = useState<Record<keyof AISettings, string>>(() => toStrings(status.settings));
  useEffect(() => setV(toStrings(status.settings)), [status.settings]);
  const u = status.usage;
  const save = useMutation({
    mutationFn: () =>
      aiAdminApi.saveSettings({
        monthly_limit_usd: Number(v.monthly_limit_usd),
        daily_limit_usd: v.daily_limit_usd.trim() === "" ? null : Number(v.daily_limit_usd),
        max_requests_per_day: Number(v.max_requests_per_day),
        max_output_tokens: Number(v.max_output_tokens),
        effort: v.effort as AISettings["effort"],
        max_questions_per_run: Number(v.max_questions_per_run),
      }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: [...AI_KEY] });
      toast("Limits saved.");
    },
  });
  const field = (k: keyof AISettings, label: string, hint?: string) => (
    <Field label={label} hint={hint}>
      <Input type="number" min={0} step="any" value={v[k]} onChange={(e) => setV((x) => ({ ...x, [k]: e.target.value }))} />
    </Field>
  );
  return (
    <Section title="Spending and usage limits" description="Checked before every request, with the worst-case cost reserved first, so parallel work cannot exceed them.">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-4">
        <dt className="text-fg-muted">This month (estimate)</dt>
        <dd className="tabular-nums">
          {usd(u.month_estimated_usd)} of {usd(u.monthly_limit_usd)}
        </dd>
        <dt className="text-fg-muted">Today (estimate)</dt>
        <dd className="tabular-nums">
          {usd(u.day_estimated_usd)}
          {u.daily_limit_usd != null ? ` of ${usd(u.daily_limit_usd)}` : ""}
        </dd>
        <dt className="text-fg-muted">Requests today</dt>
        <dd className="tabular-nums">
          {u.day_requests} of {u.max_requests_per_day}
        </dd>
        <dt className="text-fg-muted">Deployment ceiling</dt>
        <dd className="tabular-nums">{usd(u.deployment_ceiling_usd)} / month</dd>
        <dt className="text-fg-muted">Tokens reported</dt>
        <dd className="tabular-nums">
          {u.reported_input_tokens} in · {u.reported_output_tokens} out
        </dd>
        <dt className="text-fg-muted">Attempts with unknown usage</dt>
        <dd className="tabular-nums">{u.attempts_with_unknown_usage} (counted at their reserved maximum)</dd>
      </dl>
      <p className="text-xs text-fg-muted">{u.basis}</p>
      {status.stale_reservations > 0 && <Alert tone="warning">{status.stale_reservations} request(s) never reported back; they stay counted at their reserved maximum.</Alert>}
      <form
        className="grid gap-3 sm:grid-cols-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <fieldset disabled={!canManage} className="contents">
          {field("monthly_limit_usd", "Monthly limit (USD)", "0 means no paid requests. Capped by the deployment ceiling.")}
          {field("daily_limit_usd", "Daily limit (USD)", "Empty for none.")}
          {field("max_requests_per_day", "Requests per day")}
          {field("max_output_tokens", "Maximum output tokens per request")}
          {field("max_questions_per_run", "Maximum questions per run")}
          <Field label="Effort">
            <Select value={v.effort} onChange={(e) => setV((x) => ({ ...x, effort: e.target.value }))}>
              <option value="low">low (cheapest)</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </Select>
          </Field>
          {save.error ? <div className="sm:col-span-3"><Alert tone="danger">{errMsg(save.error)}</Alert></div> : null}
          {canManage && (
            <div className="sm:col-span-3">
              <Button type="submit" variant="primary" loading={save.isPending}>
                Save limits
              </Button>
            </div>
          )}
        </fieldset>
      </form>
    </Section>
  );
}

function toStrings(s: AISettings): Record<keyof AISettings, string> {
  return {
    monthly_limit_usd: String(s.monthly_limit_usd),
    daily_limit_usd: s.daily_limit_usd == null ? "" : String(s.daily_limit_usd),
    max_requests_per_day: String(s.max_requests_per_day),
    max_output_tokens: String(s.max_output_tokens),
    effort: s.effort,
    max_questions_per_run: String(s.max_questions_per_run),
  };
}

// --- Holds ----------------------------------------------------------------------------------------------

const HOLD_KINDS = ["questionnaire", "import_batch", "question", "answer_version", "knowledge_item", "proposal", "cluster"];

function HoldsSection() {
  const qc = useQueryClient();
  const holds = useQuery({ queryKey: [...AI_KEY, "holds"], queryFn: aiAdminApi.holds });
  const [kind, setKind] = useState("questionnaire");
  const [id, setId] = useState("");
  const [reason, setReason] = useState("");
  const place = useMutation({
    mutationFn: () => aiAdminApi.hold(kind, id.trim(), reason || null),
    onSuccess: () => {
      setId("");
      setReason("");
      void qc.invalidateQueries({ queryKey: [...AI_KEY] });
    },
  });
  const [releasing, setReleasing] = useState<{ kind: string; id: string } | null>(null);
  const rel = useMutation({
    mutationFn: (confirm: boolean) => aiAdminApi.release(releasing!.kind, releasing!.id, confirm),
    onSuccess: () => {
      setReleasing(null);
      void qc.invalidateQueries({ queryKey: [...AI_KEY] });
    },
  });
  const active = (holds.data ?? []).filter((h) => h.active);
  return (
    <Section title="Holds" description="A hold stops a record (and what is derived from it) from being sent, whatever else authorizes it.">
      {holds.isLoading && <LoadingBlock label="Loading holds" rows={2} />}
      {holds.error && <ErrorState title="Couldn't load holds" error={holds.error} onRetry={() => holds.refetch()} />}
      {active.length === 0 && holds.data && <p className="text-sm text-fg-muted">No active holds.</p>}
      <ul className="flex flex-col gap-1 text-sm">
        {active.map((h) => (
          <li key={h.subject_kind + h.subject_id} className="flex flex-wrap items-center gap-2">
            <Badge tone="warning">{h.subject_kind}</Badge>
            <span className="font-mono text-xs">{h.subject_id}</span>
            {h.reason && <span className="text-fg-muted">“{h.reason}”</span>}
            <span className="text-xs text-fg-muted">{formatDateTime(h.created_at)}</span>
            <Button size="sm" variant="ghost" onClick={() => setReleasing({ kind: h.subject_kind, id: h.subject_id })}>
              Release
            </Button>
          </li>
        ))}
      </ul>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          place.mutate();
        }}
      >
        <Field label="Kind">
          <Select value={kind} onChange={(e) => setKind(e.target.value)}>
            {HOLD_KINDS.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </Select>
        </Field>
        <Field label="Record ID">
          <Input value={id} onChange={(e) => setId(e.target.value)} placeholder="UUID" required pattern="[0-9a-fA-F-]{36}" />
        </Field>
        <Field label="Reason">
          <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} />
        </Field>
        <Button type="submit" loading={place.isPending}>
          Place hold
        </Button>
      </form>
      {place.error && <Alert tone="danger">{errMsg(place.error)}</Alert>}
      <Dialog open={!!releasing} onOpenChange={(o) => !o && setReleasing(null)} title="Release this hold?">
        <p className="text-sm">Releasing a hold lets the record be sent again where the policy and authorizations allow it.</p>
        {rel.error && <Alert tone="danger">{errMsg(rel.error)}</Alert>}
        <div className="mt-3 flex justify-end gap-2">
          <Button onClick={() => setReleasing(null)}>Cancel</Button>
          <Button variant="primary" onClick={() => rel.mutate(true)} loading={rel.isPending}>
            Release
          </Button>
        </div>
      </Dialog>
    </Section>
  );
}

// --- Activity -------------------------------------------------------------------------------------------

function ActivitySection() {
  const decisions = useQuery({ queryKey: [...AI_KEY, "decisions"], queryFn: aiAdminApi.decisions });
  const usage = useQuery({ queryKey: [...AI_KEY, "usage"], queryFn: aiAdminApi.usage });
  return (
    <Section title="Activity" description="Every authorization decision and every provider request, newest first.">
      <h3 className="text-sm font-medium text-fg">Authorization decisions</h3>
      {decisions.isLoading && <LoadingBlock label="Loading decisions" rows={2} />}
      {decisions.error && <ErrorState title="Couldn't load decisions" error={decisions.error} onRetry={() => decisions.refetch()} />}
      {decisions.data?.length === 0 && <p className="text-sm text-fg-muted">None yet.</p>}
      <ul className="flex max-h-80 flex-col gap-1 overflow-auto text-xs">
        {decisions.data?.map((d) => (
          <li key={d.id} className="flex flex-wrap gap-2 border-b border-border py-1">
            <span className="text-fg-muted">{formatDateTime(d.decided_at)}</span>
            <Badge tone={d.outcome === "allowed" ? "success" : d.outcome === "denied" ? "warning" : "neutral"}>{d.outcome}</Badge>
            <span>{d.workload}</span>
            {d.policy_version != null && <span className="text-fg-muted">policy v{d.policy_version}</span>}
            {d.reasons.length > 0 && <span className="text-warning">{d.reasons.join(", ")}</span>}
            {d.items.some((i) => i.allowed === false) && (
              <span className="text-fg-muted">
                withheld: {d.items.filter((i) => i.allowed === false).map((i) => `${i.kind ?? "item"} (${(i.reasons ?? []).join(", ")})`).join("; ")}
              </span>
            )}
          </li>
        ))}
      </ul>
      <h3 className="mt-2 text-sm font-medium text-fg">Provider requests</h3>
      {usage.isLoading && <LoadingBlock label="Loading requests" rows={2} />}
      {usage.error && <ErrorState title="Couldn't load requests" error={usage.error} onRetry={() => usage.refetch()} />}
      {usage.data?.length === 0 && <p className="text-sm text-fg-muted">No provider requests yet.</p>}
      {!!usage.data?.length && (
        <div className="max-h-80 overflow-auto">
          <table className="w-full text-xs">
            <thead className="text-left text-fg-muted">
              <tr>
                <th className="pr-2">When</th>
                <th className="pr-2">Model</th>
                <th className="pr-2">Status</th>
                <th className="pr-2">Tokens in / out</th>
                <th className="pr-2">Estimate</th>
                <th>Error</th>
              </tr>
            </thead>
            <tbody>
              {usage.data.map((r) => (
                <tr key={r.id} className="border-t border-border">
                  <td className="pr-2">{formatDateTime(r.created_at)}</td>
                  <td className="pr-2 font-mono">{r.model}</td>
                  <td className="pr-2">{r.status}</td>
                  <td className="pr-2 tabular-nums">{r.usage_reported ? `${r.input_tokens} / ${r.output_tokens}` : "not reported"}</td>
                  <td className="pr-2 tabular-nums">
                    {usd(r.estimated_usd)}
                    {r.cost_basis !== "reported_usage" ? ` (${r.cost_basis})` : ""}
                  </td>
                  <td>{r.error_code ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Section>
  );
}

// --- Evaluation files (demo deployments only) ------------------------------------------------------------

function ScenarioFiles() {
  const files = useQuery({
    queryKey: [...AI_KEY, "scenarios"],
    queryFn: () => api<{ name: string; size: number }[]>("/api/scenarios"),
    retry: false,
  });
  if (!files.data?.length) return null; // 404 outside a demo deployment
  return (
    <Section title="Evaluation files (synthetic)" description="SynthCo is fictional. Import the history collection under Imports and the live questionnaires under Questionnaires.">
      <ul className="flex flex-col gap-1 text-sm">
        {files.data.map((f) => (
          <li key={f.name}>
            <a className="text-accent underline" href={`/api/scenarios/files/${f.name}`} download>
              {f.name}
            </a>{" "}
            <span className="text-xs text-fg-muted">{Math.max(1, Math.round(f.size / 1024))} KB</span>
          </li>
        ))}
      </ul>
    </Section>
  );
}
