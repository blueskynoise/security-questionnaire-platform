import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, CheckCircle2, ChevronRight, CircleAlert } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { GrantGate } from "../../components/GrantGate";
import { Problems, StopDialog, useAiRefresh } from "../../components/AiReadiness";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { Card, SettingsSection } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { ApiError, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDateTime, formatRelative } from "../../lib/format";
import { AI_KEY, aiAdminApi, PROVIDER_LABEL, usd, type AccessEntry, type Problem, type Setup } from "../../lib/generation";
import { can, hasRole } from "../../lib/session";
import { AIAdvanced, errMsg, ScenarioFiles } from "./AIAdvanced";

const PURPOSES = [
  {
    key: "answers",
    label: "Answer questionnaires",
    description: "Drafts answers from your approved statements and shows which ones it used. A person approves every answer.",
  },
  {
    key: "library",
    label: "Build the answer library",
    description: "Reads past answers to suggest statements worth keeping and to point out conflicts. A person approves every statement.",
  },
] as const;

export function AISettingsPage({ session }: { session: SessionInfo }) {
  const allowed = can.manageAi(session);
  const setup = useQuery({ queryKey: [...AI_KEY, "setup"], queryFn: aiAdminApi.setup, enabled: allowed });
  if (!allowed) return <GrantGate grant="processing_access" session={session} />;
  if (setup.error) return <ErrorState title="Couldn't load AI settings" error={setup.error} onRetry={() => setup.refetch()} />;
  if (!setup.data) return <LoadingBlock label="Loading AI settings" rows={6} />;
  const s = setup.data;
  return (
    <div>
      <SetupSection s={s} />
      <AccessSection s={s} />
      <UsageSection s={s} />
      <details className="group border-t border-border py-6">
        <summary className="flex w-fit cursor-pointer list-none items-center gap-1.5 rounded-sm text-sm font-semibold text-fg">
          <ChevronRight size={14} aria-hidden="true" className="transition-transform group-open:rotate-90" /> Advanced
        </summary>
        <div className="pt-6">
          <AIAdvanced isAdmin={hasRole(session, "admin")} />
        </div>
      </details>
      <ScenarioFiles />
    </div>
  );
}

// --- Connection and purposes: one form, one confirmation ---------------------------------------------------

function SetupSection({ s }: { s: Setup }) {
  const refresh = useAiRefresh();
  const toast = useToast();
  const c = s.connection;
  const saved = {
    provider: c?.provider ?? s.options.providers[0] ?? "anthropic",
    model: c?.model ?? s.options.models[s.options.providers[0] ?? "anthropic"]?.[0] ?? "",
    ref: c?.credential_ref ?? "env:ANTHROPIC_API_KEY",
    answers: s.purposes.answers,
    library: s.purposes.library,
    nda: s.include_nda,
  };
  const key = JSON.stringify(saved);
  const [v, setV] = useState(saved);
  useEffect(() => setV(JSON.parse(key) as typeof saved), [key]);
  const [confirm, setConfirm] = useState<Asked | null>(null);
  const [turningOff, setTurningOff] = useState(false);
  const on = s.purposes.answers || s.purposes.library;
  const connectionChanged = !c || v.provider !== saved.provider || v.model !== saved.model || (v.provider !== "deterministic" && v.ref !== saved.ref);
  const dirty = connectionChanged ? !!c || v.answers || v.library : v.answers !== saved.answers || v.library !== saved.library || (v.answers && v.nda !== saved.nda);
  const save = useMutation({
    mutationFn: (confirmed: boolean) =>
      aiAdminApi.saveSetup({ provider: v.provider, model: v.model, credential_ref: v.provider === "deterministic" ? null : v.ref.trim(), answers: v.answers, library: v.library, include_nda: v.nda, confirm: confirmed, confirmed_version: confirmed ? confirm?.version : undefined }),
    onSuccess: (r) => {
      setConfirm(null);
      refresh();
      toast(r.status === "pending" ? "Saved. A second person must approve it before it applies." : "AI settings saved.");
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "expansion_requires_confirmation") setConfirm({ summary: [e.message], ...(e.details as Partial<Asked>) });
    },
  });
  const test = useMutation({ mutationFn: aiAdminApi.testConnection, onSuccess: refresh });
  const off = useMutation({
    mutationFn: () => aiAdminApi.suspend("Turned off in AI settings"),
    onSuccess: () => {
      setTurningOff(false);
      refresh();
      toast("AI is off. Nothing is sent.");
    },
  });
  const saveError = save.error && !(save.error instanceof ApiError && save.error.code === "expansion_requires_confirmation") ? save.error : null;
  const models = [...new Set([...(s.options.models[v.provider] ?? []), ...(v.provider === c?.provider ? [c.model] : [])])];
  const price = s.options.prices[v.model];
  const variable = v.ref.replace("env:", "");
  const check = c?.last_check;
  // What stops both purposes (a missing key, a limit) is said once, above them.
  const both = s.purposes.answers && s.purposes.library;
  const other = new Set(s.readiness.library.problems.map((p) => p.code));
  const sharedCodes = new Set(both ? s.readiness.answers.problems.filter((p) => other.has(p.code)).map((p) => p.code) : []);
  const shared = s.readiness.answers.problems.filter((p) => sharedCodes.has(p.code));
  return (
    <>
      {s.pending && <PendingChange s={s} />}
      <SettingsSection
        id="ai-connection"
        title="Connection"
        description={
          on ? (
            <span className="inline-flex items-center gap-1.5">
              <span className="h-1.5 w-1.5 rounded-full bg-success" aria-hidden="true" /> AI is on
            </span>
          ) : (
            "AI is off. Everything else works without it."
          )
        }
      >
        <Card className="flex flex-col gap-4 p-5">
          <fieldset disabled={!s.can.connection} className="grid gap-4 sm:grid-cols-2">
            <legend className="sr-only">Connection</legend>
            <Field label="Provider">
              <Select value={v.provider} onChange={(e) => setV((x) => ({ ...x, provider: e.target.value, model: s.options.models[e.target.value]?.[0] ?? "" }))}>
                {s.options.providers.map((p) => (
                  <option key={p} value={p}>
                    {PROVIDER_LABEL[p] ?? p}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Model" hint={price ? `${usd(price.input_per_mtok)} in, ${usd(price.output_per_mtok)} out per million tokens (list price)` : undefined}>
              <Select value={v.model} onChange={(e) => setV((x) => ({ ...x, model: e.target.value }))}>
                {models.map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </Select>
            </Field>
          </fieldset>
          {v.provider !== "deterministic" && (
            <details className="text-sm" open={!!c && !connectionChanged && !c.key_configured}>
              <summary className="w-fit cursor-pointer rounded-sm text-fg-muted hover:text-fg">
                {c && !connectionChanged ? (c.key_configured ? `API key read from ${variable} on the server` : `No API key: set ${variable} on the server`) : `API key read from ${variable} on the server`}
              </summary>
              <div className="mt-3">
                <Field label="Server variable that holds the key" hint="Set the key itself in your hosting platform, on the web and worker services. It is never entered or shown here.">
                  <Input value={v.ref} onChange={(e) => setV((x) => ({ ...x, ref: e.target.value }))} disabled={!s.can.connection} pattern="env:[A-Z0-9_]+" autoComplete="off" spellCheck={false} />
                </Field>
              </div>
            </details>
          )}
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <Button size="sm" onClick={() => test.mutate()} loading={test.isPending} disabled={!c || connectionChanged || !s.can.connection}>
              Test connection
            </Button>
            {c && !connectionChanged && check && (
              <span role="status" className={cn("inline-flex items-center gap-1.5", check.ok ? "text-success" : "text-warning")}>
                {check.ok ? <CheckCircle2 size={14} aria-hidden="true" /> : <CircleAlert size={14} aria-hidden="true" />}
                {check.message} <span className="text-fg-muted">{formatRelative(check.at)}</span>
              </span>
            )}
            {(!c || connectionChanged) && <span className="text-xs text-fg-muted">Save first, then test.</span>}
            {test.error && <span className="text-danger">{errMsg(test.error)}</span>}
          </div>
        </Card>
      </SettingsSection>

      <SettingsSection id="ai-purposes" title="What AI helps with" description="Turn on only what you want. Each one gives AI permission to read what it needs, and nothing else.">
        <Card className="divide-y divide-border">
          {shared.length > 0 && (
            <div className="p-5">
              <p className="mb-2 text-sm font-medium text-warning">Before AI can start</p>
              <Problems problems={shared} canFix={s.can.manage} onSettings />
            </div>
          )}
          {PURPOSES.map((p) => (
            <div key={p.key} className="flex flex-col gap-3 p-5">
              <Checkbox checked={v[p.key]} onChange={(e) => setV((x) => ({ ...x, [p.key]: e.target.checked }))} label={p.label} description={p.description} disabled={!s.can.manage} />
              {p.key === "answers" && v.answers && (
                <div className="pl-6">
                  <Checkbox
                    checked={v.nda}
                    onChange={(e) => setV((x) => ({ ...x, nda: e.target.checked }))}
                    label="Include statements for customers under NDA"
                    description="AI reads approved statements only. Internal-only and restricted ones are never sent."
                    disabled={!s.can.manage}
                  />
                </div>
              )}
              {s.purposes[p.key] && v[p.key] && !s.one_by_one[p.key] && <PurposeState problems={s.readiness[p.key].problems.filter((x) => !sharedCodes.has(x.code))} waiting={shared.length > 0} canFix={s.can.manage} />}
              {s.purposes[p.key] && v[p.key] && s.one_by_one[p.key] && (
                <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pl-6 text-sm text-warning">
                  <span className="min-w-0 flex-1 basis-64">AI reads only what was allowed one by one here. It finds nothing that was added since.</span>
                  <Button size="sm" onClick={() => save.mutate(false)} loading={save.isPending && !confirm} disabled={dirty || !s.can.manage} title={dirty ? "Save or discard your changes first" : undefined}>
                    Include what is added later
                  </Button>
                </div>
              )}
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-2 p-5">
            <Button variant="primary" onClick={() => save.mutate(false)} loading={save.isPending && !confirm} disabled={!dirty || !s.can.manage}>
              Save
            </Button>
            {dirty && (
              <Button variant="ghost" onClick={() => setV(saved)}>
                Discard
              </Button>
            )}
            {on && !dirty && (
              <Button variant="ghost" className="ml-auto" onClick={() => setTurningOff(true)}>
                Turn off all AI
              </Button>
            )}
            {saveError && <div className="w-full"><Alert tone="danger">{errMsg(saveError)}</Alert></div>}
          </div>
        </Card>
      </SettingsSection>

      <Dialog open={!!confirm} onOpenChange={(o) => !o && setConfirm(null)} title="Let AI read this?" wide>
        {confirm?.changed && <div className="mb-3"><Alert tone="warning">Someone changed the AI settings meanwhile. This is what would apply now.</Alert></div>}
        <Allows lines={confirm?.summary ?? []} />
        {saveError && <div className="mt-3"><Alert tone="danger">{errMsg(saveError)}</Alert></div>}
        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="primary" onClick={() => save.mutate(true)} loading={save.isPending}>
            Allow and save
          </Button>
        </div>
      </Dialog>
      <Dialog open={turningOff} onOpenChange={setTurningOff} title="Turn off all AI?">
        <p className="text-sm text-fg">Nothing more is sent, and any drafting in progress stops. Drafts and suggestions you already have stay.</p>
        {off.error && <div className="mt-3"><Alert tone="danger">{errMsg(off.error)}</Alert></div>}
        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={() => setTurningOff(false)}>Keep it on</Button>
          <Button variant="danger" onClick={() => off.mutate()} loading={off.isPending}>
            Turn off
          </Button>
        </div>
      </Dialog>
    </>
  );
}

/** What was asked, and for which version of the settings: confirming counts only for that one. */
interface Asked {
  summary: string[];
  version?: number;
  changed?: boolean;
}

function Allows({ lines }: { lines: string[] }) {
  return (
    <ul className="flex flex-col gap-3 text-sm text-fg">
      {lines.map((line) => (
        <li key={line} className="flex gap-2.5">
          <Check size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-fg-muted" />
          {line}
        </li>
      ))}
    </ul>
  );
}

function PurposeState({ problems, waiting, canFix }: { problems: Problem[]; waiting: boolean; canFix: boolean }) {
  if (!problems.length && waiting) return null;
  if (!problems.length)
    return (
      <p className="flex items-center gap-1.5 pl-6 text-xs text-success">
        <CheckCircle2 size={13} aria-hidden="true" /> Ready
      </p>
    );
  return (
    <div className="pl-6">
      <p className="mb-2 text-xs font-medium text-warning">Before it can start</p>
      <Problems problems={problems} canFix={canFix} onSettings />
    </div>
  );
}

function PendingChange({ s }: { s: Setup }) {
  const refresh = useAiRefresh();
  const decide = useMutation({ mutationFn: (ok: boolean) => (ok ? aiAdminApi.approvePolicy(s.pending!.version) : aiAdminApi.rejectPolicy(s.pending!.version)), onSuccess: refresh });
  return (
    <div className="mb-8">
      <Alert tone="warning" title="A change is waiting for a second person">
        <p>{s.pending!.mine ? "You made this change, so someone else has to approve it." : "It applies as soon as you approve it. It would allow this:"}</p>
        {!s.pending!.mine && <div className="my-3"><Allows lines={s.pending!.summary} /></div>}
        <div className="mt-2 flex gap-2">
          {!s.pending!.mine && (
            <Button size="sm" onClick={() => decide.mutate(true)} loading={decide.isPending}>
              Approve
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => decide.mutate(false)} loading={decide.isPending}>
            {s.pending!.mine ? "Withdraw" : "Reject"}
          </Button>
        </div>
        {decide.error && <p className="mt-2 text-danger">{errMsg(decide.error)}</p>}
      </Alert>
    </div>
  );
}

// --- What AI may read, by name -------------------------------------------------------------------------------

function AccessSection({ s }: { s: Setup }) {
  const access = useQuery({ queryKey: [...AI_KEY, "access"], queryFn: aiAdminApi.access });
  const [stopping, setStopping] = useState<AccessEntry | null>(null);
  const a = access.data;
  return (
    <SettingsSection id="ai-access" title="What AI may read" description="Stop any import, questionnaire or statement at any time. That always wins over a general permission.">
      {access.error && <ErrorState title="Couldn't load what AI may read" error={access.error} onRetry={() => access.refetch()} />}
      {access.isLoading && <LoadingBlock label="Loading what AI may read" rows={3} />}
      {a && (
        <Card className="divide-y divide-border">
          <Group
            title="Approved statements"
            summary={statementSummary(a.statements)}
            items={a.statements.stopped}
            canManage={s.can.manage}
            onStop={setStopping}
            emptyNote="To stop one, open it in the answer library."
          />
          <Group title="Past answers" summary={tally(a.imports, "import")} items={a.imports} canManage={s.can.manage} onStop={setStopping} />
          <Group title="Questionnaires" summary={tally(a.questionnaires, "questionnaire", a.questionnaires_total)} items={a.questionnaires} canManage={s.can.manage} onStop={setStopping} />
          {a.other_holds.length > 0 && <Group title="Single records" summary={`${a.other_holds.length} stopped`} items={a.other_holds} canManage={s.can.manage} onStop={setStopping} />}
        </Card>
      )}
      <StopDialog subject={stopping} onClose={() => setStopping(null)} />
    </SettingsSection>
  );
}

function statementSummary({ approved, usable, stopped }: { approved: number; usable: number | null; stopped: AccessEntry[] }): string {
  if (!approved) return "None approved yet";
  if (usable == null) return [`${approved} approved`, stopped.length ? `${stopped.length} stopped` : ""].filter(Boolean).join(", ");
  if (usable === approved) return `All ${approved} may be used`;
  return `${usable} of ${approved} may be used. The others are internal, left out above, or were stopped.`;
}

function tally(items: AccessEntry[], noun: string, total = items.length): string {
  if (!total) return "None yet";
  const stopped = items.filter((i) => i.state === "stopped").length;
  const allowed = items.filter((i) => i.state === "allowed").length;
  const all = `${total} ${noun}${total === 1 ? "" : "s"}`;
  if (!allowed && !stopped) return `${all}, not included`;
  return [all, allowed === items.length ? "all may be read" : `${allowed} may be read`, stopped ? `${stopped} stopped` : ""].filter(Boolean).join(", ");
}

const READS_LABEL = { answers: "for answering", library: "for the library" } as const;

function Group({ title, summary, items, canManage, onStop, emptyNote }: { title: string; summary: string; items: AccessEntry[]; canManage: boolean; onStop: (e: AccessEntry) => void; emptyNote?: string }) {
  const refresh = useAiRefresh();
  const [q, setQ] = useState("");
  const allow = useMutation({ mutationFn: (e: AccessEntry) => aiAdminApi.allow(e.kind, e.id), onSuccess: refresh });
  const shown = items.filter((i) => `${i.title} ${i.detail}`.toLowerCase().includes(q.trim().toLowerCase()));
  const head = (
    <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-3 gap-y-0.5">
      <span className="font-medium text-fg">{title}</span>
      <span className="text-fg-muted">{summary}</span>
    </span>
  );
  if (!items.length)
    return (
      <div className="px-5 py-3.5 text-sm">
        {head}
        {emptyNote && summary !== "None approved yet" && <p className="mt-0.5 text-xs text-fg-muted">{emptyNote}</p>}
      </div>
    );
  return (
    <details className="group text-sm">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-5 py-3.5 hover:bg-surface-sunken">
        {head}
        <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-fg-muted transition-transform group-open:rotate-90" />
      </summary>
      <div className="border-t border-border px-5 py-3">
        {items.length > 8 && <Input aria-label={`Find in ${title.toLowerCase()}`} placeholder="Find by name" className="mb-2" value={q} onChange={(e) => setQ(e.target.value)} />}
        <ul className="flex max-h-80 flex-col overflow-auto">
          {shown.map((i) => {
            const purposes = (Object.keys(READS_LABEL) as (keyof typeof READS_LABEL)[]).filter((k) => i.reads[k]);
            return (
              <li key={i.id} className="flex items-center gap-3 border-b border-border py-2 last:border-b-0">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-fg">{i.title}</p>
                  <p className="truncate text-xs text-fg-muted">
                    {[
                      i.detail,
                      i.state === "stopped" ? [i.changed_by && `stopped by ${i.changed_by}`, i.reason].filter(Boolean).join(": ") : purposes.length === 1 && "library" in i.reads ? `read ${READS_LABEL[purposes[0]!]}` : "",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
                {i.state === "stopped" && <Badge tone="warning">Stopped</Badge>}
                {i.state === "not_included" && <Badge tone="neutral">Not included</Badge>}
                {canManage &&
                  (i.state === "allowed" ? (
                    <Button size="sm" variant="ghost" aria-label={`Stop AI from reading ${i.title}`} onClick={() => onStop(i)}>
                      Stop
                    </Button>
                  ) : (
                    <Button size="sm" variant="ghost" aria-label={`Let AI read ${i.title}`} loading={allow.isPending && allow.variables?.id === i.id} onClick={() => allow.mutate(i)}>
                      Allow
                    </Button>
                  ))}
              </li>
            );
          })}
          {!shown.length && <li className="py-2 text-fg-muted">Nothing matches.</li>}
        </ul>
        {allow.error && <Alert tone="danger">{errMsg(allow.error)}</Alert>}
      </div>
    </details>
  );
}

// --- Usage ---------------------------------------------------------------------------------------------------

function UsageSection({ s }: { s: Setup }) {
  const activity = useQuery({ queryKey: [...AI_KEY, "activity"], queryFn: aiAdminApi.activity });
  const u = s.usage;
  const byWorkspace = u.workspace_limit_usd != null && u.workspace_limit_usd < u.deployment_ceiling_usd;
  const paid = s.connection?.provider !== "deterministic";
  const stat = (label: string, value: string, note: ReactNode) => (
    <div>
      <dt className="text-xs text-fg-muted">{label}</dt>
      <dd className="text-lg font-semibold text-fg tabular-nums">{value}</dd>
      <dd className="text-xs text-fg-muted">{note}</dd>
    </div>
  );
  return (
    <SettingsSection id="ai-usage" title="Usage" description="Estimates from list prices. Your provider's console shows the real bill and is the place to set a budget.">
      <Card>
        <dl className="grid gap-4 p-5 sm:grid-cols-2">
          {stat(
            "This month",
            usd(u.month_estimated_usd),
            paid ? (u.monthly_limit_usd > 0 ? `Requests stop at ${usd(u.monthly_limit_usd)}, a limit set ${byWorkspace ? "in Advanced" : "by this deployment"}` : "Paid requests are turned off") : "The test provider costs nothing",
          )}
          {stat("Requests today", String(u.day_requests), `Up to ${u.max_requests_per_day} a day`)}
        </dl>
        <div className="border-t border-border px-5 py-3">
          <h3 className="text-xs font-medium text-fg-muted">Recent activity</h3>
          {activity.error && <ErrorState title="Couldn't load recent activity" error={activity.error} onRetry={() => activity.refetch()} />}
          {activity.data?.length === 0 && <p className="py-2 text-sm text-fg-muted">AI hasn't been used yet.</p>}
          <ul className="divide-y divide-border">
            {activity.data?.map((r) => (
              <li key={(r.run_id ?? "") + r.workload + r.at} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2 text-sm">
                <span className="min-w-0 flex-1 truncate text-fg">
                  {r.questionnaire_id ? (
                    <Link className="hover:underline" to={`/questionnaires/${r.questionnaire_id}`}>
                      {r.title}
                    </Link>
                  ) : r.workload === "normalization" ? (
                    "Building the answer library"
                  ) : (
                    "Other work"
                  )}
                </span>
                <span className="text-xs text-fg-muted tabular-nums">
                  {r.requests} request{r.requests === 1 ? "" : "s"}
                  {r.not_completed > 0 && `, ${r.not_completed} not completed`}
                </span>
                <span className="w-16 text-right text-xs text-fg tabular-nums">{usd(r.estimated_usd)}</span>
                <time className="w-24 text-right text-xs text-fg-muted" dateTime={r.at} title={formatDateTime(r.at)}>
                  {formatRelative(r.at)}
                </time>
              </li>
            ))}
          </ul>
        </div>
      </Card>
    </SettingsSection>
  );
}
