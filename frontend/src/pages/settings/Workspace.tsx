import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Button } from "../../components/ui/Button";
import { Alert, ErrorState, LoadingBlock, PermissionDenied } from "../../components/ui/Feedback";
import { Checkbox, Field, Input } from "../../components/ui/Form";
import { SettingsSection } from "../../components/ui/Page";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, type SessionInfo, type WorkspaceSettingsResponse } from "../../lib/api";
import { can, SESSION_KEY } from "../../lib/session";

type NumField = { key: string; label: string; hint?: string; path: string[]; nullable?: boolean };

const FRESHNESS: NumField[] = [
  { key: "maintained", label: "Maintained knowledge: freshness (days)", path: ["maintained_freshness_days"] },
  { key: "ondemand", label: "On-demand knowledge: freshness (days)", hint: "Single items can override it.", path: ["on_demand_freshness_days"] },
];
const RECURRENCE: NumField[] = [
  { key: "rec_occ", label: "Recurrence: minimum occurrences", path: ["recurrence_min_occurrences"] },
  { key: "rec_q", label: "Recurrence: minimum questionnaires", path: ["recurrence_min_questionnaires"] },
];
const RETENTION: NumField[] = [
  { key: "ret_hist", label: "Historical files retention (months)", path: ["retention", "historical_files_months"], nullable: true },
  { key: "ret_sme", label: "SME communications retention (months)", path: ["retention", "sme_communications_months"], nullable: true },
  { key: "ret_ops", label: "Operational events retention (months)", path: ["retention", "operational_events_months"], nullable: true },
  { key: "ret_audit", label: "Audit records retention (months)", path: ["retention", "audit_records_months"], nullable: true },
];
const NUMBERS = [...FRESHNESS, ...RECURRENCE, ...RETENTION];

function getPath(obj: Record<string, unknown>, path: string[]): unknown {
  return path.reduce<unknown>((o, k) => (o as Record<string, unknown> | undefined)?.[k], obj);
}

export function WorkspaceSettingsPage({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["settings"], queryFn: () => api<WorkspaceSettingsResponse>("/api/settings"), enabled: can.readSettings(session) });
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [smeReview, setSmeReview] = useState(true);
  const [separate, setSeparate] = useState(false);
  const readOnly = !can.manageSettings(session);

  useEffect(() => {
    if (!q.data) return;
    setName(q.data.name);
    setValues(Object.fromEntries(NUMBERS.map((f) => [f.key, String(getPath(q.data!.settings, f.path) ?? "")])));
    setSmeReview(q.data.settings.sme_interpretation_review_required);
    setSeparate(q.data.settings.approvals.require_separate_approvers);
  }, [q.data]);

  const m = useMutation({
    mutationFn: () => {
      const settings: Record<string, unknown> = { retention: {}, approvals: { require_separate_approvers: separate }, sme_interpretation_review_required: smeReview };
      for (const f of NUMBERS) {
        const raw = values[f.key]?.trim() ?? "";
        const v = raw === "" && f.nullable ? null : Number(raw);
        if (f.path.length === 2) (settings[f.path[0]!] as Record<string, unknown>)[f.path[1]!] = v;
        else settings[f.path[0]!] = v;
      }
      return api<WorkspaceSettingsResponse>("/api/settings", { method: "PATCH", body: { name, settings } });
    },
    onSuccess: (d) => {
      qc.setQueryData(["settings"], d);
      void qc.invalidateQueries({ queryKey: SESSION_KEY });
      toast("Settings saved.");
    },
  });

  if (!can.readSettings(session)) return <PermissionDenied what="workspace settings" />;
  if (q.isLoading) return <LoadingBlock label="Loading settings" rows={6} />;
  if (q.error) return <ErrorState title="Couldn't load settings" error={q.error} onRetry={() => q.refetch()} />;
  const err = m.error instanceof ApiError ? m.error : null;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate();
  };
  const numbers = (fields: NumField[]) => (
    <div className="grid gap-5 sm:grid-cols-2">
      {fields.map((f) => (
        <Field key={f.key} label={f.label} hint={f.hint} error={err?.details && JSON.stringify(err.details).includes(f.path[f.path.length - 1]!) ? "Enter a whole number of at least 1." : null}>
          <Input
            inputMode="numeric"
            placeholder={f.nullable ? "Keep" : undefined}
            value={values[f.key] ?? ""}
            onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}
          />
        </Field>
      ))}
    </div>
  );
  return (
    <form onSubmit={submit}>
      <fieldset disabled={readOnly}>
        <SettingsSection id="s-general" title="General" description={<>Environment: {q.data?.environment}, fixed at setup.</>}>
          <Field label="Workspace name" hint="Your company's name. It appears at the top of every page and on the sign-in page.">
            <Input value={name} onChange={(e) => setName(e.target.value)} className="max-w-md" />
          </Field>
        </SettingsSection>
        <SettingsSection id="s-fresh" title="Freshness" description="How long an answer counts as current before someone should check it again.">
          {numbers(FRESHNESS)}
        </SettingsSection>
        <SettingsSection id="s-recur" title="Recurring answers" description="How often a statement must appear in past questionnaires before it's proposed for review. Rare ones can still be picked by hand.">
          {numbers(RECURRENCE)}
        </SettingsSection>
        <SettingsSection id="s-review" title="Review and approval">
          <div className="flex flex-col gap-4">
            <Checkbox
              label="Review SME interpretations before they go back to the expert"
              description="Someone checks how an expert's reply was understood before the expert is asked to confirm it."
              checked={smeReview}
              onChange={(e) => setSmeReview(e.target.checked)}
            />
            <Checkbox
              label="Require different people for accuracy and disclosure approval"
              description="When off, one authorized person may grant both. Each is still recorded separately."
              checked={separate}
              onChange={(e) => setSeparate(e.target.checked)}
            />
          </div>
        </SettingsSection>
        <SettingsSection id="s-keep" title="Retention" description="Months to keep each kind of record. Empty means nothing is deleted automatically. The values here are defaults, not your organization's policy.">
          {numbers(RETENTION)}
        </SettingsSection>
      </fieldset>
      {err && <Alert tone="danger">{err.message}</Alert>}
      {!readOnly && (
        <div className="flex justify-end border-t border-border pt-5">
          <Button type="submit" variant="primary" loading={m.isPending}>
            Save settings
          </Button>
        </div>
      )}
    </form>
  );
}
