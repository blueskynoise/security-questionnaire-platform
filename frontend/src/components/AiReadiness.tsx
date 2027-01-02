import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { AI_KEY, aiAdminApi, GEN_KEY, type AccessKind, type AccessRule, type Problem } from "../lib/generation";
import { Button, buttonClass } from "./ui/Button";
import { Alert } from "./ui/Feedback";
import { Field, Input } from "./ui/Form";
import { Dialog } from "./ui/Overlay";
import { useToast } from "./ui/Toast";

const ALLOW_LABEL: Partial<Record<AccessKind, string>> = {
  questionnaire: "Let AI read this questionnaire",
  import_batch: "Let AI read this import",
  knowledge_item: "Let AI use this statement",
};

/** Everything that stands in the way, each with the one thing that resolves it. */
export function Problems({ problems, canFix, onSettings }: { problems: Problem[]; canFix: boolean; onSettings?: boolean }) {
  const refresh = useAiRefresh();
  const allow = useMutation({ mutationFn: (p: Problem) => aiAdminApi.allow(p.fix.subject_kind!, p.fix.subject_id!), onSuccess: refresh });
  const unlimit = useMutation({ mutationFn: () => aiAdminApi.saveSettings({ monthly_limit_usd: null }), onSuccess: refresh });
  const error = allow.error ?? unlimit.error;
  const link = (to: string, label: string) => (
    <Link to={to} className={buttonClass("secondary", "sm")}>
      {label}
    </Link>
  );
  const settings = problems.find((p) => p.fix.kind === "ai_settings");
  return (
    <div className="flex flex-col gap-2">
      <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
        {problems.map((p) => (
          <li key={p.code} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 py-2.5 text-sm text-fg">
            <span className="min-w-52 flex-1">{p.message}</span>
            {canFix && p.fix.kind === "allow" && (
              <Button size="sm" onClick={() => allow.mutate(p)} loading={allow.isPending}>
                {ALLOW_LABEL[p.fix.subject_kind!] ?? "Allow"}
              </Button>
            )}
            {canFix && p.code === "no_spending_limit" && (
              <Button size="sm" onClick={() => unlimit.mutate()} loading={unlimit.isPending}>
                Remove this limit
              </Button>
            )}
            {canFix && !onSettings && p === settings && link("/settings/ai", "Open AI settings")}
            {canFix && !onSettings && p.fix.kind === "limits" && p.code !== "no_spending_limit" && link("/settings/ai", "Review usage")}
            {p.fix.kind === "library" && link("/review", "Review suggested statements")}
            {p.fix.kind === "import" && link("/imports", "Import past answers")}
          </li>
        ))}
      </ul>
      {error && <Alert tone="danger">{error.message}</Alert>}
      {!canFix && problems.some((p) => !["library", "import"].includes(p.fix.kind)) && <p className="text-xs text-fg-muted">Someone with AI settings access can resolve this in <Link to="/settings/ai" className="underline">Settings → AI</Link>.</p>}
    </div>
  );
}

/** After a permission changes, everything that shows readiness or access is out of date. */
export function useAiRefresh() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: [...AI_KEY] });
    void qc.invalidateQueries({ queryKey: [...GEN_KEY, "status"] });
  };
}

/** Asks why, then keeps AI from reading something. Also covers everything derived from it. */
export function StopDialog({ subject, onClose }: { subject: { kind: AccessKind; id: string; title: string } | null; onClose: () => void }) {
  const refresh = useAiRefresh();
  const toast = useToast();
  const [reason, setReason] = useState("");
  const stop = useMutation({
    mutationFn: () => aiAdminApi.stop(subject!.kind, subject!.id, reason.trim() || null),
    onSuccess: () => {
      refresh();
      setReason("");
      onClose();
      toast("AI can no longer read it.");
    },
  });
  return (
    <Dialog open={!!subject} onOpenChange={(o) => !o && onClose()} title="Stop AI from reading this?">
      <form
        className="flex flex-col gap-4 text-sm"
        onSubmit={(e) => {
          e.preventDefault();
          stop.mutate();
        }}
      >
        <p className="text-fg">
          <strong className="font-medium">{subject?.title}</strong>
          {subject?.kind === "knowledge_item" ? " stays in your library for you to use." : " stays here for you to use. Statements written from it are also kept from AI."}
        </p>
        <Field label="Reason" hint="Optional. Shown to whoever looks at this later.">
          <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} />
        </Field>
        {stop.error && <Alert tone="danger">{stop.error.message}</Alert>}
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={stop.isPending}>
            Stop
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/** Who may see a statement and whether AI may read it are separate. This says what decided the second. */
const RULE: Record<AccessRule, string> = {
  policy: "AI settings include approved statements like this one.",
  allowed_itself: "Allowed for this wording.",
  nda: "AI settings leave out statements for customers under NDA.",
  internal: "Internal-only statements are not sent.",
  restricted: "Restricted statements are never sent.",
  undecided: "Nobody has decided who may see it.",
  one_by_one: "AI settings allow statements one by one.",
  not_approved: "It is not approved yet.",
};

/** One line beside a questionnaire, import or statement: whether AI may read it, and the way to change it. */
export function AiAccessLine({ kind, id, title }: { kind: "import_batch" | "questionnaire" | "knowledge_item"; id: string; title: string }) {
  const refresh = useAiRefresh();
  const [stopping, setStopping] = useState(false);
  const access = useQuery({ queryKey: [...AI_KEY, "access-of", kind, id], queryFn: () => aiAdminApi.accessOf(kind, id) });
  const allow = useMutation({ mutationFn: () => aiAdminApi.allow(kind, id), onSuccess: refresh });
  const a = access.data;
  if (!a || (!a.ai_on && a.state !== "stopped")) return null; // AI is off: there is nothing to decide here
  const never = a.rule === "restricted" || a.rule === "undecided" || a.rule === "not_approved" || a.rule === "internal";
  const why = a.state === "stopped" ? [a.reason, a.changed_by && `stopped by ${a.changed_by}`].filter(Boolean).join(" · ") : a.rule && RULE[a.rule];
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      <span className="text-fg">{a.state === "allowed" ? "AI may read this" : a.state === "stopped" || kind === "knowledge_item" ? "AI may not read this" : "Not included in what AI may read"}</span>
      {a.state === "allowed" && a.can_stop && (
        <Button size="sm" variant="ghost" className="h-7" onClick={() => setStopping(true)}>
          Stop
        </Button>
      )}
      {a.state !== "allowed" && a.can_allow && !never && (
        <Button size="sm" variant="ghost" className="h-7" onClick={() => allow.mutate()} loading={allow.isPending}>
          Allow
        </Button>
      )}
      {why && <p className="w-full text-xs text-fg-muted">{why}</p>}
      {allow.error && <Alert tone="danger">{allow.error.message}</Alert>}
      <StopDialog subject={stopping ? { kind, id, title } : null} onClose={() => setStopping(false)} />
    </div>
  );
}
