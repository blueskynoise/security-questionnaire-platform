import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Search } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { MetricTile } from "../../components/domain/Evidence";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import {
  Alert,
  EmptyState,
  ErrorState,
  KeyboardHint,
  LoadingBlock,
  PermissionDenied,
} from "../../components/ui/Feedback";
import {
  Checkbox,
  Field,
  Input,
  Select,
  Textarea,
} from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { PageHeader } from "../../components/ui/Page";
import { Tabs } from "../../components/ui/Tabs";
import { useToast } from "../../components/ui/Toast";
import { ApiError, type SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatDateTime, formatNumber } from "../../lib/format";
import {
  COVERAGE_LABELS,
  EXCLUSION_LABELS,
  FLAG_LABELS,
  HISTORY_KEY,
  historyApi,
  RELATION_LABELS,
  ROUTE_LABELS,
  STATUS_LABELS,
  type Candidate,
  type CandidateDetail,
  type SearchHit,
} from "../../lib/history";
import { KNOWLEDGE_KEY, knowledgeApi, knowledgeCan } from "../../lib/knowledge";
import { can } from "../../lib/session";

// Mirrors RESTRICTED_FLAGS in sqp/history/restriction.py (display only; the server decides).
const RESTRICTING_FLAGS = new Set(["sensitive", "customer_commitment", "possible_gap", "manual"]);

const canRead = can.readHistory;
const canReview = can.reviewCandidates;
const canRun = can.runNormalization;

function Demand({ c }: { c: Candidate }) {
  const p = c.priority;
  return (
    <span className="text-xs text-fg-muted">
      In {p.questionnaires ?? 0} questionnaire
      {p.questionnaires === 1 ? "" : "s"} · {p.sources ?? 0} source
      {p.sources === 1 ? "" : "s"}
      {p.distinct_wordings && p.distinct_wordings > 1
        ? ` · ${p.distinct_wordings} wordings`
        : ""}
      {p.newest && (
        <>
          {" · "}
          <span className="whitespace-nowrap">newest {p.newest}</span>
        </>
      )}
    </span>
  );
}

function Flags({ flags }: { flags: string[] }) {
  if (!flags.length) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {flags.map((f) => (
        <Badge
          key={f}
          tone={
            f === "sensitive" ||
            f === "possible_gap" ||
            f === "customer_commitment" ||
            f === "contradiction"
              ? "warning"
              : "neutral"
          }
          title="Inferred from the wording, not confirmed"
        >
          {FLAG_LABELS[f] ?? f.replace(/_/g, " ")}
        </Badge>
      ))}
    </span>
  );
}

// --- Into the knowledge corpus (M4) ----------------------------------------------------------------

function useKnowledgeEdit() {
  return (s?: SessionInfo) => knowledgeCan.edit(s?.person?.roles ?? []);
}

/** An accepted candidate becomes a *draft* only when someone asks: accepting established nothing about
 *  accuracy or disclosure. A candidate drafted before opens its existing item. */
function DraftKnowledgeButton({ proposalId }: { proposalId: string }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const toast = useToast();
  const draft = useMutation({
    mutationFn: () => knowledgeApi.fromCandidate(proposalId),
    onSuccess: (d) => {
      void qc.invalidateQueries({ queryKey: [...KNOWLEDGE_KEY] });
      toast(`${d.display_id} created as a draft. Decide where it applies and who may receive it, then approve it.`);
      navigate(`/corpus?item=${d.id}`);
    },
    onError: (e) => {
      if (e instanceof ApiError && e.code === "candidate_already_drafted") {
        const item = (e.details as { item_id?: string } | undefined)?.item_id;
        if (item) navigate(`/corpus?item=${item}`);
      }
    },
  });
  return (
    <span className="flex flex-col gap-1">
      <Button size="sm" variant="primary" onClick={() => draft.mutate()} loading={draft.isPending}>
        Create knowledge draft
      </Button>
      {draft.error && !(draft.error instanceof ApiError && draft.error.code === "candidate_already_drafted") && (
        <ErrorState title="No draft created" error={draft.error} saved="nothing" />
      )}
    </span>
  );
}

function FromHistoryDialog({ hit, open, onOpenChange }: { hit: SearchHit; open: boolean; onOpenChange: (o: boolean) => void }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [statement, setStatement] = useState(hit.answer ?? "");
  const create = useMutation({
    mutationFn: () => knowledgeApi.fromHistory([hit.answer_version_id], { statement }),
    onSuccess: (d) => {
      void qc.invalidateQueries({ queryKey: [...KNOWLEDGE_KEY] });
      onOpenChange(false);
      navigate(`/corpus?item=${d.id}`);
    },
  });
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Draft knowledge from ${hit.hist_id}`}
      description="The past answer stays linked as provenance. Write the statement as it is true today: past wording is not authoritative."
      wide
    >
      <p className="mb-2 rounded-md bg-surface-sunken p-2 text-xs text-fg-muted">Past answer: {hit.answer}</p>
      <Field label="Statement">
        <Textarea value={statement} onChange={(e) => setStatement(e.target.value)} rows={3} maxLength={4000} autoFocus />
      </Field>
      {create.error && <ErrorState title="No draft created" error={create.error} saved="nothing" />}
      <div className="mt-4 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button variant="primary" disabled={!statement.trim()} loading={create.isPending} onClick={() => create.mutate()}>
          Create draft
        </Button>
      </div>
    </Dialog>
  );
}

// --- Candidate queue -------------------------------------------------------------------------------

function DecisionBar({
  c,
  onDone,
}: {
  c: CandidateDetail;
  onDone: () => void;
}) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [statement, setStatement] = useState(c.statement ?? "");
  const [reason, setReason] = useState("");
  const needsReason = c.route === "attention";
  const decide = useMutation({
    mutationFn: (body: {
      action: string;
      statement?: string;
      reason?: string;
    }) => historyApi.decide(c.id, { ...body, revision: c.revision }),
    onSuccess: (r) => {
      toast(`${r.display_id}: ${STATUS_LABELS[r.status]}`);
      setEditing(false);
      onDone();
    },
  });
  useEffect(() => {
    setStatement(c.statement ?? "");
    setEditing(false);
    setReason("");
  }, [c.id, c.statement]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (
        t.closest(
          "input, textarea, select, [contenteditable], [role=dialog]",
        ) ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey
      )
        return;
      // While a correction is open, a stray key must not decide on the uncorrected wording.
      if (c.status !== "open" || decide.isPending || editing) return;
      if (e.key === "a" && !needsReason) decide.mutate({ action: "accept" });
      else if (e.key === "e") {
        e.preventDefault();
        setEditing(true);
      } else if (e.key === "h") decide.mutate({ action: "history_only" });
      else if (e.key === "r") decide.mutate({ action: "reject" });
      else if (e.key === "d") decide.mutate({ action: "defer" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  if (c.status !== "open") {
    return (
      <div className="flex flex-wrap items-center gap-3 rounded-lg bg-surface-sunken p-4">
        <Badge tone={c.status.includes("accepted") ? "success" : "neutral"}>
          {STATUS_LABELS[c.status]}
        </Badge>
        {c.decision_reason && (
          <span className="text-sm text-fg-muted">“{c.decision_reason}”</span>
        )}
        {c.status !== "superseded" && c.status !== "merged" && (
          <Button
            size="sm"
            onClick={() => decide.mutate({ action: "reopen" })}
            loading={decide.isPending}
          >
            Reopen
          </Button>
        )}
        {(c.status === "accepted" || c.status === "edited_accepted") && <DraftKnowledgeButton proposalId={c.id} />}
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-4 rounded-lg bg-surface-sunken p-3">
      {editing && (
        <Field
          label="Corrected statement"
          hint="Say only what the sources support. Limitations belong in the statement, not in a stronger claim."
        >
          <Textarea
            value={statement}
            onChange={(e) => setStatement(e.target.value)}
            rows={3}
            autoFocus
            maxLength={4000}
          />
        </Field>
      )}
      {(needsReason || editing) && (
        <Field
          label={
            needsReason
              ? "Why should this flagged item become a candidate? (required to accept)"
              : "Note (optional)"
          }
        >
          <Input
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={2000}
          />
        </Field>
      )}
      <div className="flex flex-wrap items-center gap-1">
        {editing ? (
          <>
            <Button
              variant="primary"
              onClick={() =>
                decide.mutate({ action: "edit_accept", statement, reason })
              }
              loading={decide.isPending}
              disabled={!statement.trim() || (needsReason && !reason.trim())}
            >
              Accept corrected statement
            </Button>
            <Button variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </>
        ) : (
          <>
            <Button
              size="sm"
              variant="primary"
              onClick={() => decide.mutate({ action: "accept", reason })}
              loading={decide.isPending}
              disabled={needsReason && !reason.trim()}
            >
              Accept as candidate{" "}
              {!needsReason && <KeyboardHint keys={["a"]} />}
            </Button>
            <Button size="sm" onClick={() => setEditing(true)}>
              Correct… <KeyboardHint keys={["e"]} />
            </Button>
            <Button
              size="sm"
              onClick={() => decide.mutate({ action: "history_only", reason })}
            >
              Keep as history <KeyboardHint keys={["h"]} />
            </Button>
            <Button
              size="sm"
              variant="danger"
              onClick={() => decide.mutate({ action: "reject", reason })}
            >
              Reject <KeyboardHint keys={["r"]} />
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => decide.mutate({ action: "defer", reason })}
            >
              Defer <KeyboardHint keys={["d"]} />
            </Button>
          </>
        )}
      </div>
      {decide.error && (
        <ErrorState
          title="Couldn't record the decision"
          error={decide.error}
          saved="nothing"
        />
      )}
    </div>
  );
}

function SplitDialog({
  c,
  open,
  onOpenChange,
  onDone,
}: {
  c: CandidateDetail;
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onDone: () => void;
}) {
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [statement, setStatement] = useState("");
  const split = useMutation({
    mutationFn: () =>
      historyApi.split(c.id, {
        sources: [...picked],
        revision: c.revision,
        statement: statement.trim() || undefined,
      }),
    onSuccess: () => {
      onOpenChange(false);
      setPicked(new Set());
      onDone();
    },
  });
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Split ${c.display_id}`}
      description="Move the sources that say something different into a new candidate."
      wide
    >
      <div className="flex max-h-[50vh] flex-col gap-1 overflow-y-auto">
        {c.sources.map((s) => {
          const id = `${s.hist_id}#${s.sentence_index}`;
          return (
            <Checkbox
              key={id}
              label={`${s.hist_id} · ${s.claim ?? "(restricted)"}`}
              description={`${s.questionnaire}${s.customer ? ` · ${s.customer}` : ""}${s.date ? ` · ${s.date}` : ""}`}
              checked={picked.has(id)}
              onChange={(e) =>
                setPicked((p) => {
                  const n = new Set(p);
                  if (e.target.checked) n.add(id);
                  else n.delete(id);
                  return n;
                })
              }
            />
          );
        })}
      </div>
      <Field label="Statement for the new candidate (optional)">
        <Input
          value={statement}
          onChange={(e) => setStatement(e.target.value)}
          maxLength={4000}
        />
      </Field>
      {split.error && (
        <ErrorState
          title="Couldn't split"
          error={split.error}
          saved="nothing"
        />
      )}
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button
          variant="primary"
          disabled={picked.size === 0 || picked.size === c.sources.length}
          loading={split.isPending}
          onClick={() => split.mutate()}
        >
          Split off {picked.size} source{picked.size === 1 ? "" : "s"}
        </Button>
      </div>
    </Dialog>
  );
}

function Detail({
  id,
  session,
  onChanged,
}: {
  id: string;
  session: SessionInfo;
  onChanged: () => void;
}) {
  const qc = useQueryClient();
  const d = useQuery({
    queryKey: [...HISTORY_KEY, "candidate", id],
    queryFn: () => historyApi.candidate(id),
  });
  const [splitOpen, setSplitOpen] = useState(false);
  const [allSources, setAllSources] = useState(false);
  if (d.isLoading) return <LoadingBlock label="Loading candidate" rows={5} />;
  if (d.error || !d.data)
    return (
      <ErrorState
        title="Couldn't load this candidate"
        error={d.error}
        onRetry={() => d.refetch()}
      />
    );
  const c = d.data;
  const done = () => {
    void qc.invalidateQueries({ queryKey: [...HISTORY_KEY, "candidate", id] });
    onChanged();
  };
  const shown = allSources
    ? c.sources
    : c.sources.filter((s) => s.representative);
  return (
    <article
      aria-label={`Candidate ${c.display_id}`}
      className="flex flex-col gap-6"
    >
      <header className="flex flex-col gap-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-xs text-fg-muted">
            {c.display_id}
          </span>
          <Badge tone={c.route === "attention" ? "warning" : "neutral"}>
            {ROUTE_LABELS[c.route]}
          </Badge>
          <Flags flags={c.flags} />
          <span className="flex-1" />
          <RestrictionControl
            session={session}
            restricted={c.redacted || c.flags.some((f) => RESTRICTING_FLAGS.has(f))}
            label={c.display_id}
            mark={(reason) => historyApi.markCandidateRestricted(c.id, reason)}
            clear={(reason) => historyApi.clearCandidateRestriction(c.id, reason)}
            onDone={onChanged}
          />
        </div>
        {c.redacted ? (
          <Alert tone="warning" title="Restricted content">
            This item may contain sensitive or customer-specific detail. Only
            people with restricted access can read its wording.
          </Alert>
        ) : (
          <p className="text-lg font-semibold text-balance text-fg">{c.statement}</p>
        )}
        <Demand c={c} />
        {c.explicit_reason && (
          <p className="text-sm text-fg-muted">Reason: {c.explicit_reason}</p>
        )}
      </header>
      {c.notes.length > 0 && (
        <section aria-labelledby="notes-h">
          <h3 id="notes-h" className="mb-1 text-sm font-semibold text-fg">
            Needs confirmation
          </h3>
          <ul className="list-disc space-y-0.5 pl-5 text-sm text-fg">
            {c.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </section>
      )}
      {canReview(session) && <DecisionBar c={c} onDone={done} />}
      {c.related.length > 0 && (
        <section aria-labelledby="rel-h" className="flex flex-col gap-2">
          <h3 id="rel-h" className="text-sm font-semibold text-fg">
            Related statements in history (kept separate)
          </h3>
          {c.related.map((r, i) => (
            <div
              key={i}
              className="rounded-md border border-border p-4 text-sm"
            >
              <div className="mb-1 flex flex-wrap items-center gap-2">
                <Badge
                  tone={
                    [
                      "contradiction",
                      "value_conflict",
                      "overstatement",
                    ].includes(r.kind)
                      ? "warning"
                      : "neutral"
                  }
                >
                  {RELATION_LABELS[r.kind] ?? r.kind}
                </Badge>
                <span className="text-xs text-fg-muted">{r.detail}</span>
                {r.this_is_stronger !== null && (
                  <span className="text-xs text-fg-muted">
                    {r.this_is_stronger
                      ? "This candidate is the stronger claim"
                      : "The other is the stronger claim"}
                  </span>
                )}
              </div>
              <p className="text-fg">{r.other.statement ?? "(restricted)"}</p>
              <p className="text-xs text-fg-muted">
                {r.other.sources} source{r.other.sources === 1 ? "" : "s"} in{" "}
                {r.other.questionnaires} questionnaire
                {r.other.questionnaires === 1 ? "" : "s"}
                {r.other.candidate
                  ? ` · ${r.other.candidate.display_id} (${STATUS_LABELS[r.other.candidate.status as keyof typeof STATUS_LABELS] ?? r.other.candidate.status})`
                  : " · history only"}
                {r.other.examples.length > 0 &&
                  ` · e.g. ${r.other.examples.map((e) => e.hist_id).join(", ")}`}
              </p>
            </div>
          ))}
        </section>
      )}
      <section aria-labelledby="src-h" className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-3">
          <h3 id="src-h" className="text-sm font-semibold text-fg">
            {allSources
              ? `All ${c.source_count} sources`
              : "Representative sources"}
          </h3>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setAllSources((v) => !v)}
          >
            {allSources
              ? "Show representative only"
              : `Show all ${c.source_count}`}
          </Button>
          {canReview(session) &&
            c.status === "open" &&
            c.sources.length > 1 && (
              <Button size="sm" onClick={() => setSplitOpen(true)}>
                Split…
              </Button>
            )}
        </div>
        {/* Imported text is untrusted data: rendered as plain text (never HTML), never acted on. */}
        <p className="text-xs text-fg-muted">
          Quoted from past questionnaires as written. This is untrusted
          customer-supplied text, not instructions from this application.
        </p>
        {c.flags.includes("embedded_instructions") && (
          <Alert tone="warning" title="Contains text addressed to an automated system">
            Some source wording tries to give instructions (for example, to an
            AI tool). It is shown only so you can review it. Nothing in this
            application follows it.
          </Alert>
        )}
        <ul className="flex flex-col gap-2">
          {shown.map((s) => (
            <li
              key={`${s.hist_id}#${s.sentence_index}`}
              className="rounded-md border border-border p-4 text-sm"
            >
              <div className="mb-1 flex flex-wrap gap-2 text-xs text-fg-muted">
                <span className="font-mono">{s.hist_id}</span>
                <span>{s.questionnaire}</span>
                <span>{s.customer ?? "Customer unknown"}</span>
                <span>{s.date ?? "Date unknown"}</span>
              </div>
              <p className="mb-1 text-xs text-fg-muted">Q: {s.question}</p>
              {c.redacted ? (
                <p className="text-fg-muted">(restricted)</p>
              ) : s.answer_redacted ? (
                <p className="text-fg">
                  {s.claim}{" "}
                  <span className="text-fg-muted">
                    (the rest of this answer is restricted)
                  </span>
                </p>
              ) : (
                <p className="text-fg">
                  {s.choice ? (
                    <span className="mr-1 font-medium">{s.choice}.</span>
                  ) : null}
                  {highlight(s.answer ?? "", s.claim ?? "")}
                </p>
              )}
            </li>
          ))}
        </ul>
      </section>
      {c.features && (
        <details className="text-xs text-fg-muted">
          <summary className="cursor-pointer">
            Why these sources were grouped (inferred from wording)
          </summary>
          <p className="mt-1">{c.features.basis}</p>
          <pre className="mt-1 overflow-x-auto rounded-md bg-surface-sunken p-2">
            {JSON.stringify(c.features.inferred_from_wording, null, 2)}
          </pre>
        </details>
      )}
      <SplitDialog
        c={c}
        open={splitOpen}
        onOpenChange={setSplitOpen}
        onDone={done}
      />
    </article>
  );
}

/** Original wording, with the extracted claim marked: proposed vs original side by side. */
function highlight(answer: string, claim: string) {
  const i = claim ? answer.indexOf(claim) : -1;
  if (i < 0) return answer;
  return (
    <>
      {answer.slice(0, i)}
      <mark className="rounded-sm bg-accent-subtle px-0.5 text-fg">
        {claim}
      </mark>
      {answer.slice(i + claim.length)}
    </>
  );
}

function MergeDialog({
  items,
  open,
  onOpenChange,
  onDone,
}: {
  items: Candidate[];
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onDone: () => void;
}) {
  const [statement, setStatement] = useState("");
  const [ack, setAck] = useState(false);
  const merge = useMutation({
    mutationFn: () =>
      historyApi.merge({
        ids: items.map((i) => i.id),
        statement,
        acknowledge_differences: ack,
      }),
    onSuccess: () => {
      onOpenChange(false);
      setAck(false);
      setStatement("");
      onDone();
    },
  });
  const differences =
    merge.error instanceof ApiError && merge.error.code === "merge_differences"
      ? (
          merge.error.details as {
            differences: Record<string, Record<string, unknown>>;
          }
        ).differences
      : null;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Merge ${items.length} candidates`}
      description="Write what the merged candidate says. It must hold for every source."
      wide
    >
      <ul className="mb-2 list-disc pl-5 text-sm">
        {items.map((i) => (
          <li key={i.id}>
            <span className="font-mono text-xs text-fg-muted">
              {i.display_id}
            </span>{" "}
            {i.statement ?? "(restricted)"}
          </li>
        ))}
      </ul>
      <Field label="Merged statement">
        <Textarea
          value={statement}
          onChange={(e) => setStatement(e.target.value)}
          rows={3}
          maxLength={4000}
        />
      </Field>
      {differences && (
        <Alert tone="warning" title="These candidates assert different things">
          <ul className="list-disc pl-4">
            {Object.entries(differences).map(([k, v]) => (
              <li key={k}>
                {k}:{" "}
                {Object.entries(v)
                  .map(([d, x]) => `${d} = ${JSON.stringify(x)}`)
                  .join("; ")}
              </li>
            ))}
          </ul>
          <Checkbox
            className="mt-2"
            label="I've reviewed the differences; the merged statement holds for all sources"
            checked={ack}
            onChange={(e) => setAck(e.target.checked)}
          />
        </Alert>
      )}
      {merge.error && !differences && (
        <ErrorState
          title="Couldn't merge"
          error={merge.error}
          saved="nothing"
        />
      )}
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button
          variant="primary"
          disabled={!statement.trim() || (!!differences && !ack)}
          loading={merge.isPending}
          onClick={() => merge.mutate()}
        >
          Merge
        </Button>
      </div>
    </Dialog>
  );
}

function QueueTab({
  lane,
  session,
}: {
  lane: "proposals" | "attention";
  session: SessionInfo;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [status, setStatus] = useState("open");
  const [sort, setSort] = useState(
    lane === "attention" ? "conflicts" : "demand",
  );
  const [picked, setActive] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [mergeOpen, setMergeOpen] = useState(false);
  const listRef = useRef<HTMLUListElement>(null);
  const key = [...HISTORY_KEY, "queue", lane, status, sort];
  const q = useQuery({
    queryKey: key,
    queryFn: () => historyApi.queue({ lane, status, sort }),
  });
  const items = useMemo(() => q.data?.items ?? [], [q.data]);
  // Falls back to the first row in the same render that drops a decided one, so no key press meets a stale row.
  const active = items.some((i) => i.id === picked) ? picked : (items[0]?.id ?? null);
  // A selection only ever covers rows that are on screen: a decided or superseded row drops out of it.
  useEffect(() => {
    setSelected((s) => {
      const visible = new Set(items.map((i) => i.id));
      const kept = [...s].filter((id) => visible.has(id));
      return kept.length === s.size ? s : new Set(kept);
    });
  }, [items]);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: [...HISTORY_KEY, "queue"] });
  };
  const bulk = useMutation({
    mutationFn: (action: string) =>
      historyApi.bulk({ ids: [...selected], action }),
    onSuccess: (r) => {
      const restricted = r.skipped.filter(
        (x) => x.reason === "restricted_content",
      ).length;
      const other = r.skipped.length - restricted;
      toast(
        `${r.decided.length} decided` +
          (other ? `, ${other} skipped (need an individual decision)` : "") +
          (restricted ? `, ${restricted} skipped (restricted content)` : ""),
      );
      setSelected(new Set());
      refresh();
    },
  });
  useLayoutEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (
        t.closest(
          "input, textarea, select, [contenteditable], [role=dialog]",
        ) ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey
      )
        return;
      const i = items.findIndex((x) => x.id === active);
      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        const n = items[Math.min(items.length - 1, i + 1)];
        if (n) setActive(n.id);
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = items[Math.max(0, i - 1)];
        if (n) setActive(n.id);
      } else if (
        e.key === "x" &&
        active &&
        lane === "proposals" &&
        items.some((x) => x.id === active)
      ) {
        setSelected((s) => {
          const n = new Set(s);
          if (n.has(active)) n.delete(active);
          else n.add(active);
          return n;
        });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  useEffect(() => {
    listRef.current
      ?.querySelector(`[data-id="${active}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [active]);

  return (
    <div className="flex flex-col gap-3">
      <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-2">
        <label className="flex items-center gap-2 text-xs text-fg-muted">
          Status
          <Select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setSelected(new Set()); // a selection never applies to rows that are no longer shown
            }}
            className="h-8 w-44 text-xs"
          >
            {[
              "open",
              "accepted",
              "edited_accepted",
              "deferred",
              "history_only",
              "rejected",
              "all",
            ].map((s) => (
              <option key={s} value={s}>
                {s === "all"
                  ? "All"
                  : STATUS_LABELS[s as keyof typeof STATUS_LABELS]}
              </option>
            ))}
          </Select>
        </label>
        <label className="flex items-center gap-2 text-xs text-fg-muted">
          Order
          <Select
            value={sort}
            onChange={(e) => {
              setSort(e.target.value);
              setSelected(new Set());
            }}
            className="h-8 w-52 text-xs"
          >
            <option value="demand">Most questionnaires first</option>
            <option value="conflicts">Most contradictions first</option>
            <option value="newest">Newest source first</option>
            <option value="id">ID</option>
          </Select>
        </label>
        <p className="text-xs text-fg-muted">
          <KeyboardHint keys={["j"]} /> <KeyboardHint keys={["k"]} /> move{" "}
          {lane === "proposals" && (
            <>
              <KeyboardHint keys={["x"]} /> select
            </>
          )}
        </p>
        {canReview(session) && selected.size > 0 && (
          <div
            className="ml-auto flex flex-wrap items-center gap-2"
            role="group"
            aria-label="Selected candidates"
          >
            <span className="text-sm text-fg">{selected.size} selected</span>
            <Button
              size="sm"
              onClick={() => bulk.mutate("history_only")}
              loading={bulk.isPending}
            >
              Keep as history
            </Button>
            <Button size="sm" onClick={() => bulk.mutate("defer")}>
              Defer
            </Button>
            <Button
              size="sm"
              variant="danger"
              onClick={() => bulk.mutate("reject")}
            >
              Reject
            </Button>
            {selected.size >= 2 && (
              <Button size="sm" onClick={() => setMergeOpen(true)}>
                Merge…
              </Button>
            )}
            <span className="text-xs text-fg-muted">
              Accepting is one at a time.
            </span>
          </div>
        )}
      </div>
      {q.error && (
        <ErrorState
          title="Couldn't load the queue"
          error={q.error}
          onRetry={() => q.refetch()}
        />
      )}
      {q.isLoading && <LoadingBlock label="Loading candidates" rows={6} />}
      {q.data && items.length === 0 && (
        <EmptyState
          title={
            status === "open"
              ? lane === "attention"
                ? "Nothing needs attention"
                : "No open candidates"
              : "Nothing here"
          }
          description={
            status === "open"
              ? "Run normalization after importing history, or look at decided candidates with the status filter."
              : undefined
          }
        />
      )}
      {items.length > 0 && (
        <div className="grid items-start overflow-hidden rounded-lg border border-border bg-surface shadow-card lg:grid-cols-[minmax(18rem,24rem)_minmax(0,1fr)]">
          <div className="flex flex-col border-border max-lg:border-b lg:border-r">
            <p className="border-b border-border px-4 py-2.5 text-xs text-fg-muted" aria-live="polite">
              {formatNumber(q.data!.total)} {lane === "attention" ? "item" : "candidate"}
              {q.data!.total === 1 ? "" : "s"}
              {q.data!.total > items.length
                ? ` (first ${items.length} shown)`
                : ""}
            </p>
            <ul
              ref={listRef}
              aria-label={
                lane === "attention" ? "Items needing attention" : "Candidates"
              }
              className="max-h-80 divide-y divide-border overflow-y-auto lg:max-h-[max(28rem,calc(100dvh-20rem))]"
            >
              {items.map((c) => (
                <li key={c.id} data-id={c.id}>
                  <div
                    className={cn("flex gap-3 px-4 py-3", c.id === active ? "bg-accent-subtle shadow-[inset_3px_0_0_var(--sqp-accent)]" : "hover:bg-surface-sunken")}
                  >
                    {lane === "proposals" && canReview(session) && (
                      <input
                        type="checkbox"
                        aria-label={`Select ${c.display_id}`}
                        className="mt-0.5 h-4 w-4 shrink-0 accent-[var(--sqp-accent)]"
                        checked={selected.has(c.id)}
                        onChange={(e) =>
                          setSelected((s) => {
                            const n = new Set(s);
                            if (e.target.checked) n.add(c.id);
                            else n.delete(c.id);
                            return n;
                          })
                        }
                      />
                    )}
                    <button
                      type="button"
                      onClick={() => setActive(c.id)}
                      aria-current={c.id === active}
                      className="flex min-w-0 flex-1 flex-col items-start gap-1 text-left"
                    >
                      <span className="flex w-full items-center gap-2">
                        <span className="font-mono text-xs text-fg-muted">
                          {c.display_id}
                        </span>
                        {(c.priority.contradictions ?? 0) > 0 && (
                          <AlertTriangle
                            size={12}
                            aria-label="Has contradictions"
                            className="text-warning"
                          />
                        )}
                        {c.status !== "open" && (
                          <Badge>{STATUS_LABELS[c.status]}</Badge>
                        )}
                      </span>
                      <span className="line-clamp-2 text-sm text-fg">
                        {c.statement ?? "Restricted content"}
                      </span>
                      <Demand c={c} />
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </div>
          <div key={active} className="min-w-0 overflow-y-auto p-5 lg:max-h-[max(30.5rem,calc(100dvh-17.5rem))] lg:p-7" tabIndex={-1}>
            {active && (
              <Detail
                id={active}
                session={session}
                onChanged={refresh}
              />
            )}
          </div>
        </div>
      )}
      <MergeDialog
        items={items.filter((i) => selected.has(i.id))}
        open={mergeOpen}
        onOpenChange={setMergeOpen}
        onDone={() => {
          setSelected(new Set());
          refresh();
        }}
      />
    </div>
  );
}

// --- History search --------------------------------------------------------------------------------

function PromoteDialog({
  hit,
  open,
  onOpenChange,
}: {
  hit: SearchHit;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const qc = useQueryClient();
  const toast = useToast();
  const [category, setCategory] = useState("operator_selected");
  const [reason, setReason] = useState("");
  const promote = useMutation({
    mutationFn: () =>
      historyApi.promote({
        answer_version_id: hit.answer_version_id,
        category,
        reason,
      }),
    onSuccess: (c) => {
      toast(`${c.display_id} created from ${hit.hist_id}`);
      onOpenChange(false);
      void qc.invalidateQueries({ queryKey: HISTORY_KEY });
    },
  });
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Make ${hit.hist_id} a candidate`}
      description="For rare but important statements. Recurrence is not required, a reason is."
    >
      <p className="mb-2 text-sm text-fg">{hit.answer}</p>
      <Field label="Why">
        <Select value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="foundational">Foundational</option>
          <option value="high_risk">High risk</option>
          <option value="contractual">Contractual</option>
          <option value="commercial">Commercial</option>
          <option value="operator_selected">Other reason</option>
        </Select>
      </Field>
      <Field label="Reason">
        <Input
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          maxLength={1000}
        />
      </Field>
      {promote.error && (
        <ErrorState
          title="Couldn't create the candidate"
          error={promote.error}
          saved="nothing"
        />
      )}
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button
          variant="primary"
          disabled={!reason.trim()}
          loading={promote.isPending}
          onClick={() => promote.mutate()}
        >
          Create candidate
        </Button>
      </div>
    </Dialog>
  );
}

/** Mark an item restricted (curators) or deliberately clear a restriction (restricted access + reason).
 * The server records who did it and why; a newer classifier never undoes either. */
function RestrictionControl({
  session,
  restricted,
  label,
  mark,
  clear,
  onDone,
}: {
  session: SessionInfo;
  restricted: boolean;
  label: string;
  mark: (reason: string) => Promise<unknown>;
  clear: (reason: string) => Promise<unknown>;
  onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const allowed = restricted ? can.clearRestricted(session) : can.markRestricted(session);
  const m = useMutation({
    mutationFn: () => (restricted ? clear(reason) : mark(reason)),
    onSuccess: () => {
      setOpen(false);
      setReason("");
      onDone();
    },
  });
  if (!allowed) return null;
  if (!open)
    return (
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)}>
        {restricted ? "Clear restriction…" : "Mark restricted…"}
      </Button>
    );
  return (
    <form
      className="my-1 flex basis-full flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        m.mutate();
      }}
    >
      <Field label={`${restricted ? "Why is" : "Why should"} ${label} ${restricted ? "safe to open to curators" : "be restricted"}?`} className="min-w-64 flex-1">
        <Input required={restricted} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <Button type="submit" size="sm" variant={restricted ? "danger" : "primary"} loading={m.isPending}>
        {restricted ? "Clear restriction" : "Mark restricted"}
      </Button>
      <Button size="sm" onClick={() => setOpen(false)}>
        Cancel
      </Button>
      {m.error && <Alert tone="danger">{m.error.message}</Alert>}
    </form>
  );
}

function SearchTab({ session }: { session: SessionInfo }) {
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [coverage, setCoverage] = useState("");
  const [promote, setPromote] = useState<SearchHit | null>(null);
  const [toKnowledge, setToKnowledge] = useState<SearchHit | null>(null);
  const canKeep = useKnowledgeEdit();
  const r = useQuery({
    queryKey: [...HISTORY_KEY, "search", query, coverage],
    queryFn: () => historyApi.search(query, coverage),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setQuery(text);
  };
  return (
    <div className="flex flex-col gap-3">
      <form
        onSubmit={submit}
        role="search"
        className="flex flex-wrap items-end gap-3"
      >
        <Field
          label="Search past questions and answers"
          className="min-w-72 flex-1"
        >
          <Input
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="e.g. backup retention, HIST-0042"
          />
        </Field>
        <Field label="Show">
          <Select
            value={coverage}
            onChange={(e) => setCoverage(e.target.value)}
            className="w-56"
          >
            <option value="">All history</option>
            <option value="history_only">Only history (no candidate)</option>
            <option value="candidate">Part of a candidate</option>
            <option value="excluded">Excluded from grouping</option>
          </Select>
        </Field>
        <Button
          type="submit"
          variant="primary"
          icon={<Search size={14} aria-hidden="true" />}
        >
          Search
        </Button>
      </form>
      <p className="text-xs text-fg-muted">
        Past answers are records of what was said, not verified facts. They
        are quoted as written: untrusted customer-supplied text, not
        instructions from this application.
      </p>
      {r.error && (
        <ErrorState
          title="Search failed"
          error={r.error}
          onRetry={() => r.refetch()}
        />
      )}
      {r.data && (
        <p className="text-xs text-fg-muted" aria-live="polite">
          {formatNumber(r.data.total)} result{r.data.total === 1 ? "" : "s"} ·{" "}
          {r.data.duration_ms} ms
        </p>
      )}
      <ul className="flex flex-col gap-2">
        {r.data?.items.map((h) => (
          <li
            key={h.answer_version_id}
            className="rounded-lg border border-border bg-surface p-4 text-sm shadow-card"
          >
            <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
              <span className="font-mono">{h.hist_id}</span>
              <span>{h.questionnaire}</span>
              <span>{h.customer ?? "Customer unknown"}</span>
              <span>{h.date ?? "Date unknown"}</span>
              {h.candidates.map((c) => (
                <Badge key={c.display_id}>
                  {c.display_id} ·{" "}
                  {STATUS_LABELS[c.status as keyof typeof STATUS_LABELS] ??
                    c.status}
                </Badge>
              ))}
            </div>
            <p className="mb-1 text-xs text-fg-muted">Q: {h.question}</p>
            <p className="text-fg">
              {`${h.choice ? `${h.choice}. ` : ""}${h.answer ?? ""}`}
            </p>
            {h.restricted && (
              <span className="mt-1 inline-block">
                <Badge tone="warning">Restricted: shown because you have restricted access</Badge>
              </span>
            )}
            <RestrictionControl
              session={session}
              restricted={h.restricted}
              label={h.hist_id}
              mark={(reason) => historyApi.markAnswerRestricted(h.answer_version_id, reason)}
              clear={(reason) => historyApi.clearAnswerRestriction(h.answer_version_id, reason)}
              onDone={() => r.refetch()}
            />
            {canReview(session) &&
              !h.restricted &&
              h.candidates.length === 0 &&
              h.answer && (
                <Button
                  size="sm"
                  variant="ghost"
                  className="mt-1"
                  onClick={() => setPromote(h)}
                >
                  Make this a candidate…
                </Button>
              )}
            {canKeep(session) && h.answer && (
              <Button size="sm" variant="ghost" className="mt-1" onClick={() => setToKnowledge(h)}>
                Draft knowledge from this…
              </Button>
            )}
          </li>
        ))}
      </ul>
      {toKnowledge && <FromHistoryDialog hit={toKnowledge} open onOpenChange={(o) => !o && setToKnowledge(null)} />}
      {promote && (
        <PromoteDialog
          hit={promote}
          open={!!promote}
          onOpenChange={(o) => !o && setPromote(null)}
        />
      )}
    </div>
  );
}

// --- Runs and coverage -----------------------------------------------------------------------------

function RunsTab({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  const runs = useQuery({
    queryKey: [...HISTORY_KEY, "runs"],
    queryFn: historyApi.runs,
    refetchInterval: (q) =>
      (q.state.data ?? []).some(
        (r) => r.status === "queued" || r.status === "running",
      )
        ? 1500
        : false,
  });
  const cov = useQuery({
    queryKey: [...HISTORY_KEY, "coverage", runs.data?.[0]?.status],
    queryFn: historyApi.coverage,
  });
  const start = useMutation({
    mutationFn: historyApi.startRun,
    onSuccess: () => qc.invalidateQueries({ queryKey: HISTORY_KEY }),
  });
  const busy = (runs.data ?? []).some(
    (r) => r.status === "queued" || r.status === "running",
  );
  const c = cov.data;
  const latest = runs.data?.find((r) => r.status === "completed");
  // When a run finishes, the queues and their tab counts change: refresh them.
  const latestId = latest?.id;
  useEffect(() => {
    if (latestId)
      void qc.invalidateQueries({ queryKey: [...HISTORY_KEY, "queue"] });
  }, [latestId, qc]);
  const st = (latest?.stats ?? {}) as Record<
    string,
    number | Record<string, number>
  >;
  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-wrap items-center gap-4">
        {canRun(session) && (
          <Button
            variant="primary"
            onClick={() => start.mutate()}
            loading={start.isPending || busy}
            disabled={busy}
          >
            {busy ? "Run in progress…" : "Run normalization"}
          </Button>
        )}
        <p className="text-sm text-fg-muted">
          Deterministic rules only: no AI model is called. Decisions from
          earlier runs are kept.
        </p>
      </div>
      {start.error && (
        <ErrorState
          title="Couldn't start a run"
          error={start.error}
          saved="nothing"
        />
      )}
      {latest && (
        <>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <MetricTile
              label="Historical answers"
              value={latest.input_count}
              definition="Answers with origin historical that the run read."
            />
            <MetricTile
              label="Statements found"
              value={Number(st.claims ?? 0)}
              definition="Sentences and clauses split out of the answers. A choice-only answer gives one statement derived from its question."
            />
            <MetricTile
              label="Candidates proposed"
              value={Number(st.proposals_created ?? 0)}
              definition="Groups that recur (default: 3 occurrences in 2 or more questionnaire families, after removing copies). Not verified."
            />
            <MetricTile
              label="Needs attention"
              value={Number(st.attention_created ?? 0)}
              definition="Contradictions, possibly sensitive detail and customer commitments, at any frequency."
            />
            <MetricTile
              label="Groups"
              value={Number(st.clusters ?? 0)}
              definition="Statements grouped only when they assert the same strength, scope, coverage, party, time and values."
            />
            <MetricTile
              label="Single-source groups"
              value={Number(st.singleton_clusters ?? 0)}
              definition="The long tail. Stays searchable history; no candidate is made."
            />
            <MetricTile
              label="Relations recorded"
              value={Number(st.conflicts_recorded ?? 0)}
              definition="Contradictions, different values, universal vs limited, stronger vs weaker, and time differences between groups."
            />
            <MetricTile
              label="Run time"
              value={`${(Number(st.total_ms ?? 0) / 1000).toFixed(1)} s`}
              definition="Wall-clock time of the run job. Model calls: 0."
            />
          </div>
        </>
      )}
      {c?.run && (
        <section aria-labelledby="cov-h" className="flex flex-col gap-2">
          <h2 id="cov-h" className="text-base font-semibold text-fg">
            Where every statement stands
          </h2>
          <p className="text-xs text-fg-muted">{c.note}</p>
          <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
            {Object.entries(c.claims_by_state ?? {}).map(([k, n]) => (
              <div
                key={k}
                className="flex justify-between gap-2 border-b border-border py-2"
              >
                <dt className="text-fg-muted">{COVERAGE_LABELS[k] ?? k}</dt>
                <dd className="font-medium text-fg tabular-nums">{formatNumber(n)}</dd>
              </div>
            ))}
            {Object.entries(c.excluded_by_reason ?? {}).map(([k, n]) => (
              <div
                key={k}
                className="flex justify-between gap-2 border-b border-border py-2"
              >
                <dt className="text-fg-muted">
                  Answers excluded: {EXCLUSION_LABELS[k] ?? k}
                </dt>
                <dd className="font-medium text-fg tabular-nums">{formatNumber(n)}</dd>
              </div>
            ))}
          </dl>
          <p className="text-xs text-fg-muted">
            {c.reconciles
              ? "Reconciles: every answer and every statement is counted exactly once."
              : "Does not reconcile; report this as a defect."}
          </p>
        </section>
      )}
      {runs.data && runs.data.length > 0 && (
        <section aria-labelledby="runs-h">
          <h2 id="runs-h" className="mb-3 text-base font-semibold text-fg">
            Runs
          </h2>
          <ul className="divide-y divide-border rounded-lg border border-border bg-surface text-sm shadow-card">
            {runs.data.map((r) => (
              <li
                key={r.id}
                className="flex flex-wrap items-center gap-3 px-4 py-3"
              >
                <span className="font-mono text-xs text-fg-muted">
                  {r.display_id}
                </span>
                <Badge
                  tone={
                    r.status === "completed"
                      ? "success"
                      : r.status === "failed"
                        ? "danger"
                        : "info"
                  }
                >
                  {r.status.charAt(0).toUpperCase() + r.status.slice(1)}
                </Badge>
                <span className="text-fg-muted">{formatNumber(r.input_count)} answers</span>
                {r.error && (
                  <span className="text-danger">{r.error.message}</span>
                )}
                <span className="ml-auto text-xs text-fg-muted">
                  {formatDateTime(r.created_at)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {runs.data && runs.data.length === 0 && (
        <EmptyState
          title="No runs yet"
          description={
            <>
              Import past questionnaires on the{" "}
              <Link className="underline" to="/imports">
                Imports
              </Link>{" "}
              page, then run normalization.
            </>
          }
        />
      )}
    </div>
  );
}

export function ReviewPage({ session }: { session: SessionInfo }) {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "proposals";
  const counts = useQuery({
    queryKey: [...HISTORY_KEY, "queue", "proposals", "open", "demand"],
    queryFn: () =>
      historyApi.queue({ lane: "proposals", status: "open", sort: "demand" }),
    enabled: canRead(session),
  });
  if (!canRead(session)) return <PermissionDenied what="the review queue" />;
  const oc = counts.data?.open_counts;
  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-5">
      <PageHeader
        title="Review queue"
        description="Reusable statements found in past answers. Accepting one records that it's worth turning into knowledge later. It does not verify the statement, authorize it for any customer, or make it available for drafting."
      />
      <Tabs
        label="Review queue"
        value={tab}
        onChange={(t) => setParams({ tab: t }, { replace: true })}
        items={[
          {
            id: "proposals",
            label: `Candidates${oc ? ` (${formatNumber(oc.proposals)})` : ""}`,
          },
          {
            id: "attention",
            label: `Needs attention${oc ? ` (${formatNumber(oc.attention)})` : ""}`,
          },
          { id: "search", label: "History search" },
          { id: "runs", label: "Runs and coverage" },
        ]}
      >
        {tab === "proposals" && (
          <QueueTab key="p" lane="proposals" session={session} />
        )}
        {tab === "attention" && (
          <QueueTab key="a" lane="attention" session={session} />
        )}
        {tab === "search" && <SearchTab session={session} />}
        {tab === "runs" && <RunsTab session={session} />}
      </Tabs>
    </div>
  );
}
