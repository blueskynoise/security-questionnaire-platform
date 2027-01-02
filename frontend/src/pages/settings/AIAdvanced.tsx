import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError } from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import { AI_KEY, aiAdminApi, PROVIDER_LABEL, usd, type AdminDestination, type AISettings, type PolicyResponse } from "../../lib/generation";

const MODE_LABEL: Record<string, string> = {
  disabled: "Off",
  explicit_records: "Single records",
  authorized_sources: "On",
};

// What a general permission covers, by what AI is used for.
const COVERS: Record<string, string[]> = { knowledge: ["generation"], questionnaire: ["generation"], import_batch: ["generation", "normalization"] };

const WORKLOAD_LABEL: Record<string, string> = { generation: "answering questionnaires", normalization: "building the answer library" };

export function errMsg(e: unknown): string | null {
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

/** Controls that few workspaces need: how data is handled, more than one connection, limits and the record
 *  of every decision. The ordinary setup is AISettings.tsx. */
export function AIAdvanced({ isAdmin }: { isAdmin: boolean }) {
  const status = useQuery({ queryKey: [...AI_KEY, "status"], queryFn: aiAdminApi.status });
  const policy = useQuery({ queryKey: [...AI_KEY, "policy"], queryFn: aiAdminApi.policy });
  if (status.error) return <ErrorState title="Couldn't load the advanced settings" error={status.error} onRetry={() => status.refetch()} />;
  if (policy.error) return <ErrorState title="Couldn't load how data is handled" error={policy.error} onRetry={() => policy.refetch()} />;
  if (!status.data || !policy.data) return <LoadingBlock label="Loading advanced settings" rows={4} />;
  return (
    <div className="flex flex-col gap-8">
      <LimitsSection status={status.data} canManage={isAdmin} />
      <HandlingSection policy={policy.data} />
      <ConnectionsSection status={status.data} canManage={isAdmin} />
      <LogSection policy={policy.data} />
    </div>
  );
}

function Section({ title, description, children, actions }: { title: string; description?: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3" aria-label={title}>
      <div className="flex flex-wrap items-end gap-2 border-b border-border pb-1">
        <div>
          <h3 className="text-sm font-semibold text-fg">{title}</h3>
          {description && <p className="text-sm text-fg-muted">{description}</p>}
        </div>
        <div className="ml-auto flex gap-2">{actions}</div>
      </div>
      {children}
    </section>
  );
}

// --- How data is handled --------------------------------------------------------------------------------

function HandlingSection({ policy }: { policy: PolicyResponse }) {
  const qc = useQueryClient();
  const toast = useToast();
  const cur = policy.current;
  const general = Object.values(cur?.standing ?? {}).some((x) => x.length > 0);
  const permission = cur?.mode === "explicit_records" ? "single_records" : general ? "general" : "one_by_one";
  const used = Object.values(cur?.destinations ?? {}).flatMap((d) => d.workloads);
  const initial = { permission, sensitivity: cur?.sensitivity ?? "withhold_flagged", identifiers: cur?.identifiers ?? "pseudonymize", dual: cur?.dual_approval ?? false };
  const [v, setV] = useState(initial);
  useEffect(() => setV(initial), [cur?.version]);
  const save = useConfirmable(
    (confirm) =>
      aiAdminApi.proposePolicy({
        mode: v.permission === "single_records" ? "explicit_records" : "authorized_sources",
        // Left out when it stays as it is.
        standing: v.permission === permission ? undefined : Object.fromEntries(Object.entries(COVERS).map(([kind, w]) => [kind, v.permission === "general" ? w.filter((x) => used.includes(x)) : []])),
        sensitivity: v.sensitivity,
        identifiers: v.identifiers,
        dual_approval: v.dual,
        destinations: Object.fromEntries(Object.entries(cur?.destinations ?? {}).map(([id, d]) => [id, d.workloads])),
        note: "Changed in advanced AI settings",
        confirm_expansion: confirm,
      }),
    (r) => {
      void qc.invalidateQueries({ queryKey: [...AI_KEY] });
      toast(r.status === "pending" ? "Saved. A second person must approve it." : "Saved.");
    },
  );
  if (!cur || cur.mode === "disabled") return null;
  return (
    <Section title="How data is handled">
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.m.mutate(false);
        }}
      >
        <Field label="Permission" hint="One by one: every import, questionnaire and statement must be allowed separately, and new ones are not included.">
          <Select value={v.permission} onChange={(e) => setV((x) => ({ ...x, permission: e.target.value }))}>
            <option value="general">General permission, minus what you stop</option>
            <option value="one_by_one">One by one</option>
            {permission === "single_records" && <option value="single_records">Single records, allowed through the API</option>}
          </Select>
        </Field>
        <Field label="Customer names and identifiers">
          <Select value={v.identifiers} onChange={(e) => setV((x) => ({ ...x, identifiers: e.target.value }))}>
            <option value="pseudonymize">Replace before sending</option>
            <option value="original">Send as written</option>
          </Select>
        </Field>
        <Field label="Answers flagged as sensitive">
          <Select value={v.sensitivity} onChange={(e) => setV((x) => ({ ...x, sensitivity: e.target.value }))}>
            <option value="withhold_flagged">Never send</option>
            <option value="not_applied">Allow (only answers a person restricted are withheld)</option>
          </Select>
        </Field>
        <div className="self-center">
          <Checkbox checked={v.dual} onChange={(e) => setV((x) => ({ ...x, dual: e.target.checked }))} label="Require a second person" description="Changes that let AI read or do more wait for someone else to approve them." />
        </div>
        {save.error ? <div className="sm:col-span-2"><Alert tone="danger">{errMsg(save.error)}</Alert></div> : null}
        <div className="sm:col-span-2">
          <Button type="submit" loading={save.m.isPending} disabled={JSON.stringify(v) === JSON.stringify(initial)}>
            Save data handling
          </Button>
        </div>
      </form>
      <Dialog open={!!save.pending} onOpenChange={(o) => !o && save.setPending(null)} title="Let AI read more?">
        <p className="text-sm">This removes a restriction on what is sent to the AI provider.</p>
        <div className="mt-4 flex justify-end gap-2">
          <Button onClick={() => save.setPending(null)}>Cancel</Button>
          <Button variant="primary" onClick={() => save.m.mutate(true)} loading={save.m.isPending}>
            Remove the restriction
          </Button>
        </div>
      </Dialog>
    </Section>
  );
}

// --- Providers ------------------------------------------------------------------------------------------

function ConnectionsSection({ status, canManage }: { status: import("../../lib/generation").AIStatus; canManage: boolean }) {
  const [editing, setEditing] = useState<AdminDestination | "new" | null>(null);
  return (
    <Section
      title="Connections"
      description="One connection serves everything. Add another to keep a second provider account or model ready."
      actions={
        canManage && (
          <Button size="sm" icon={<Plus size={14} aria-hidden="true" />} onClick={() => setEditing("new")}>
            Add connection
          </Button>
        )
      }
    >
      {status.destinations.length === 0 && <p className="text-sm text-fg-muted">None yet. Choose a provider above.</p>}
      <ul className="flex flex-col gap-2">
        {status.destinations.map((d) => (
          <li key={d.id} className="rounded-md border border-border p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-fg">{d.name}</span>
              <span className="text-fg-muted">
                {d.provider} · {d.model}
              </span>
              {d.status !== "enabled" && <Badge tone="neutral">Off</Badge>}
              {d.provider !== "deterministic" && !d.credential_configured && <Badge tone="warning">No API key on the server</Badge>}
              {d.authorization_lapsed && <Badge tone="warning">Changed since it was turned on</Badge>}
              {!d.price_known && <Badge tone="danger">Unknown price</Badge>}
              {canManage && (
                <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setEditing(d)}>
                  Edit
                </Button>
              )}
            </div>
            <p className="mt-1 text-xs text-fg-muted">
              {d.authorized_workloads.length ? `Used for ${d.authorized_workloads.map((x) => WORKLOAD_LABEL[x] ?? x).join(" and ")}` : "Not in use"}
              {d.credential_ref && ` · key from ${d.credential_ref.replace("env:", "")}`}
            </p>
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
    <Dialog open onOpenChange={(o) => !o && onClose()} title={dest ? `Edit ${dest.name}` : "Add connection"}>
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
                {PROVIDER_LABEL[p] ?? p}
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
          <Field label="API key variable" hint="The name of the server environment variable that holds the key: env:ANTHROPIC_API_KEY or env:SQP_AI_KEY_<NAME>. Never paste a key here.">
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
        monthly_limit_usd: v.monthly_limit_usd.trim() === "" ? null : Number(v.monthly_limit_usd),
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
    <Section title="Limits" description={`Optional. This deployment already stops at an estimated ${usd(u.deployment_ceiling_usd)} a month; a limit here can only be lower.`}>
      {status.stale_reservations > 0 && <Alert tone="warning">{status.stale_reservations} request(s) never reported back; they stay counted at their reserved maximum.</Alert>}
      <form
        className="grid gap-3 sm:grid-cols-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <fieldset disabled={!canManage} className="contents">
          {field("monthly_limit_usd", "Monthly limit (USD)", "Empty: the deployment's limit applies.")}
          {field("daily_limit_usd", "Daily limit (USD)", "Empty: none.")}
          {field("max_requests_per_day", "Requests per day")}
          {field("max_output_tokens", "Output tokens per request")}
          {field("max_questions_per_run", "Questions per run")}
          <Field label="Effort">
            <Select value={v.effort} onChange={(e) => setV((x) => ({ ...x, effort: e.target.value }))}>
              <option value="low">Low (fastest, cheapest)</option>
              <option value="medium">Medium</option>
              <option value="high">High</option>
            </Select>
          </Field>
          {save.error ? <div className="sm:col-span-3"><Alert tone="danger">{errMsg(save.error)}</Alert></div> : null}
          {canManage && (
            <div className="sm:col-span-3">
              <Button type="submit" loading={save.isPending}>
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
    monthly_limit_usd: s.monthly_limit_usd == null ? "" : String(s.monthly_limit_usd),
    daily_limit_usd: s.daily_limit_usd == null ? "" : String(s.daily_limit_usd),
    max_requests_per_day: String(s.max_requests_per_day),
    max_output_tokens: String(s.max_output_tokens),
    effort: s.effort,
    max_questions_per_run: String(s.max_questions_per_run),
  };
}

// --- Activity -------------------------------------------------------------------------------------------

function LogSection({ policy }: { policy: PolicyResponse }) {
  const decisions = useQuery({ queryKey: [...AI_KEY, "decisions"], queryFn: aiAdminApi.decisions });
  const usage = useQuery({ queryKey: [...AI_KEY, "usage"], queryFn: aiAdminApi.usage });
  return (
    <Section title="Full record" description="Every change of permission, every decision to send or withhold, and every request.">
      <h4 className="text-xs font-medium text-fg-muted">Permission changes</h4>
      <ol className="flex max-h-60 flex-col gap-1 overflow-auto text-xs" tabIndex={0} aria-label="Permission changes">
        {policy.versions.length === 0 && <li className="text-sm text-fg-muted">None yet.</li>}
        {policy.versions.map((v) => (
          <li key={v.version} className="flex flex-wrap gap-2 border-b border-border py-1">
            <span className="text-fg-muted">{formatDateTime(v.created_at)}</span>
            <span className="text-fg">{MODE_LABEL[v.mode] ?? v.mode}</span>
            <Badge tone={v.status === "active" ? "success" : v.status === "pending" ? "warning" : "neutral"}>{v.status}</Badge>
            {v.note && <span className="text-fg-muted">{v.note}</span>}
          </li>
        ))}
      </ol>
      <h4 className="mt-2 text-xs font-medium text-fg-muted">Decisions to send or withhold</h4>
      {decisions.isLoading && <LoadingBlock label="Loading decisions" rows={2} />}
      {decisions.error && <ErrorState title="Couldn't load decisions" error={decisions.error} onRetry={() => decisions.refetch()} />}
      {decisions.data?.length === 0 && <p className="text-sm text-fg-muted">None yet.</p>}
      <ul className="flex max-h-60 flex-col gap-1 overflow-auto text-xs" tabIndex={0} aria-label="Decisions to send or withhold">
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
      <h4 className="mt-2 text-xs font-medium text-fg-muted">Requests</h4>
      {usage.isLoading && <LoadingBlock label="Loading requests" rows={2} />}
      {usage.error && <ErrorState title="Couldn't load requests" error={usage.error} onRetry={() => usage.refetch()} />}
      {usage.data?.length === 0 && <p className="text-sm text-fg-muted">No provider requests yet.</p>}
      {!!usage.data?.length && (
        <div className="max-h-60 overflow-auto" tabIndex={0} role="region" aria-label="Requests">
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

export function ScenarioFiles() {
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
