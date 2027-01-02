import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ChevronRight, MoreHorizontal, Plus, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { Badge } from "../../components/ui/Badge";
import { Button, IconButton } from "../../components/ui/Button";
import { Alert } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Select, Textarea } from "../../components/ui/Form";
import { Menu, type MenuItem } from "../../components/ui/Menu";
import { Segmented } from "../../components/ui/Page";
import { api, type Scope } from "../../lib/api";
import { cn } from "../../lib/cn";
import { formatMonth, plural } from "../../lib/format";
import { FLAG_LABELS } from "../../lib/history";
import type { Applicability, Disclosure, NdaRule, RevisionBody } from "../../lib/knowledge";
import { differences, missing, type Choice, type Fate, type Statement, type Wording } from "../../lib/review";

const SHOWN = 3;

/** Words that set a statement apart from its rivals, marked by weight and underline, not by color alone. */
export function Differing({ text, others }: { text: string; others: string[] }) {
  return (
    <>
      {differences(text, others).map((p, i) =>
        p.mark ? (
          <mark key={i} className="rounded-sm bg-accent-subtle px-0.5 font-semibold text-fg underline decoration-accent decoration-2 underline-offset-4">
            {p.text}
          </mark>
        ) : (
          p.text
        ),
      )}
    </>
  );
}

function quoted(answer: string, claim: string): ReactNode {
  const i = claim ? answer.indexOf(claim) : -1;
  if (i < 0) return answer;
  return (
    <>
      {answer.slice(0, i)}
      <mark className="rounded-sm bg-accent-subtle px-0.5 text-fg">{claim}</mark>
      {answer.slice(i + claim.length)}
    </>
  );
}

function Quote({ w }: { w: Wording }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const from = w.examples[0];
  return (
    <li>
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)} className="group flex w-full items-start gap-1.5 rounded-sm py-1 text-left">
        <ChevronRight size={14} aria-hidden="true" className={cn("mt-0.5 shrink-0 text-fg-muted transition-transform", open && "rotate-90")} />
        <span className="min-w-0 flex-1">
          <span className="text-sm text-fg group-hover:underline group-hover:decoration-border-strong group-hover:underline-offset-4">“{w.text}”</span>{" "}
          <span className="text-xs whitespace-nowrap text-fg-muted">
            {w.sources === 1 && from ? [from.customer ?? from.title, from.date && formatMonth(from.date)].filter(Boolean).join(", ") : `${w.sources} times${w.newest ? `, last in ${formatMonth(w.newest)}` : ""}`}
          </span>
        </span>
      </button>
      {open && (
        // Imported text is untrusted data: shown as plain text, never acted on.
        <ul id={id} className="mt-1 mb-2 ml-5 flex flex-col gap-3 border-l border-border pl-3">
          {w.examples.map((e, n) => (
            <li key={`${e.hist_id}-${n}`} className="text-sm">
              <p className="text-xs text-fg-muted">
                {[e.customer ?? "Customer unknown", e.title, e.date && formatMonth(e.date)].filter(Boolean).join(" · ")}
              </p>
              <p className="mt-0.5 text-fg-muted">{e.question}</p>
              <p className="mt-0.5 text-fg">
                {e.restricted ? (
                  <span className="text-fg-muted">The rest of this answer is restricted.</span>
                ) : (
                  <>
                    {e.choice && <span className="font-medium">{e.choice}. </span>}
                    {quoted(e.answer ?? "", w.text)}
                  </>
                )}
              </p>
            </li>
          ))}
          {w.sources > w.examples.length && <li className="text-xs text-fg-muted">and {plural(w.sources - w.examples.length, "more answer")} with the same words</li>}
        </ul>
      )}
    </li>
  );
}

/** The past answers behind a statement, grouped by what they literally say. */
function Evidence({ s, limit = SHOWN }: { s: Statement; limit?: number }) {
  const [all, setAll] = useState(false);
  const ws = s.wordings ?? [];
  return (
    <div>
      <ul className="flex flex-col">{(all ? ws : ws.slice(0, limit)).map((w) => <Quote key={w.text} w={w} />)}</ul>
      {ws.length > limit && (
        <button type="button" onClick={() => setAll(!all)} className="mt-1 ml-5 rounded-sm text-xs text-fg-muted underline underline-offset-2 hover:text-fg">
          {all ? "Show fewer" : `Show ${plural(ws.length - limit, "more wording")}`}
        </button>
      )}
    </div>
  );
}

// --- Where it applies and who may see it ----------------------------------------------------------------

function ScopePicker({ value, onChange, scopes, suggested, canCreate }: { value: string[]; onChange: (ids: string[]) => void; scopes: Scope[]; suggested: string | null; canCreate: boolean }) {
  const qc = useQueryClient();
  const [name, setName] = useState<string | null>(null);
  const create = useMutation({
    mutationFn: (n: string) => api<Scope>("/api/scopes", { method: "POST", body: { kind: "product", name: n } }),
    onSuccess: (s) => {
      qc.setQueryData<Scope[]>(["scopes"], (old) => [...(old ?? []), s]);
      void qc.invalidateQueries({ queryKey: ["scopes"] });
      onChange([...value, s.id]);
      setName(null);
    },
  });
  const active = scopes.filter((s) => s.status === "active");
  // One click for a product past answers name and the workspace doesn't know yet.
  const offer = suggested && suggested.length <= 60 && !active.some((s) => suggested.toLowerCase().includes(s.name.toLowerCase())) ? suggested : null;
  const chip = "inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-xs font-medium has-focus-visible:outline-2 has-focus-visible:outline-focus";
  return (
    <div className="flex flex-col gap-2">
      <div role="group" aria-label="Products it applies to" className="flex flex-wrap items-center gap-1.5">
        {active.map((s) => {
          const on = value.includes(s.id);
          return (
            <label key={s.id} className={cn(chip, on ? "border-accent bg-accent-subtle text-fg" : "border-border text-fg-muted hover:text-fg")}>
              <input type="checkbox" className="sr-only" checked={on} onChange={() => onChange(on ? value.filter((x) => x !== s.id) : [...value, s.id])} />
              {s.name}
            </label>
          );
        })}
        {canCreate && offer && (
          <button type="button" disabled={create.isPending} onClick={() => create.mutate(offer)} className={cn(chip, "border-dashed border-border-strong text-fg hover:border-accent")}>
            <Plus size={12} aria-hidden="true" /> Add “{offer}”
          </button>
        )}
        {canCreate && name === null && (
          <button type="button" onClick={() => setName("")} className={cn(chip, "border-dashed border-border-strong text-fg-muted hover:text-fg")}>
            <Plus size={12} aria-hidden="true" /> {active.length || offer ? "Add another" : "Add a product"}
          </button>
        )}
      </div>
      {name !== null && (
        <form
          className="flex max-w-sm items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) create.mutate(name.trim());
          }}
        >
          <Input aria-label="Name of the product or service" autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={200} placeholder="Product or service" />
          <Button type="submit" size="sm" loading={create.isPending} disabled={!name.trim()}>
            Add
          </Button>
          <IconButton label="Cancel" icon={<X size={14} aria-hidden="true" />} onClick={() => setName(null)} />
        </form>
      )}
      {create.error && <Alert tone="danger">{create.error.message}</Alert>}
      {!active.length && !canCreate && <p className="text-xs text-fg-muted">No products are set up yet. An administrator can add them in Settings.</p>}
    </div>
  );
}

const split = (v: string) => v.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);

const WHERE: { value: Applicability; label: string }[] = [
  { value: "general", label: "Everything" },
  { value: "scoped", label: "Some products" },
  { value: "customer_specific", label: "One customer" },
];
const WHO: { value: Disclosure; label: string }[] = [
  { value: "external", label: "Anyone" },
  { value: "nda", label: "Under NDA" },
  { value: "internal", label: "Internal only" },
];
const SHARE: Record<Disclosure, string> = {
  unknown: "OK to share",
  external: "OK to share with any customer",
  nda: "OK to share under NDA",
  internal: "Keep it internal",
  restricted: "Keep it restricted",
};

/** Confirming that something is accurate says of what, so that nobody confirms it for more than they meant. */
function where(b: RevisionBody, scopes: Scope[]): string {
  const names = b.applicability === "scoped" ? scopes.filter((x) => b.scope_ids.includes(x.id)).map((x) => x.name) : b.applicability === "customer_specific" ? b.customer_refs : [];
  if (names.length) return ` for ${names.length > 3 ? `these ${names.length}` : names.join(", ")}`;
  return b.applicability === "general" ? ", for everything" : "";
}

/** What one statement will say, where it holds and who may see it, and the two separate confirmations. */
export function StatementForm({
  s,
  c,
  onChange,
  scopes,
  canApprove,
  canCreateScopes,
  editing,
  onEdit,
  textRef,
}: {
  s: Statement;
  c: Choice;
  onChange: (c: Choice) => void;
  scopes: Scope[];
  canApprove: boolean;
  canCreateScopes: boolean;
  /** The wording can be changed here. Until asked for, the statement above stands as it is. */
  editing: boolean;
  onEdit: () => void;
  textRef?: (el: HTMLTextAreaElement | null) => void;
}) {
  const id = useId();
  const b = c.body;
  const set = (patch: Partial<RevisionBody>) => onChange({ ...c, body: { ...b, ...patch } });
  const [customers, setCustomers] = useState(b.customer_refs.join(", "));
  const [listed, setListed] = useState(b.nda_customer_refs.join(", "));
  const [more, setMore] = useState(!!b.limitations || !!b.disclosure_restrictions);
  const gap = missing(c);
  const reworded = b.statement.trim() !== s.suggested?.trim();
  const link = "self-start rounded-sm text-xs text-fg-muted underline underline-offset-2 hover:text-fg";
  const row = "flex flex-col gap-1.5 @2xl:flex-row @2xl:items-start @2xl:gap-4";
  const name = "shrink-0 text-sm text-fg-muted @2xl:w-28 @2xl:pt-1.5";
  return (
    <div className="flex flex-col gap-4">
      {editing && (
        <div>
          <Textarea
            ref={textRef}
            aria-label="Wording in the library"
            value={b.statement}
            onChange={(e) => set({ statement: e.target.value })}
            rows={2}
            maxLength={4000}
            style={{ minHeight: 0 }}
            className="[field-sizing:content]"
          />
          {reworded && (
            <button type="button" className={cn(link, "mt-1")} onClick={() => set({ statement: s.suggested ?? "" })}>
              Back to the suggested wording
            </button>
          )}
        </div>
      )}
      <div className={row}>
        <span className={name}>Applies to</span>
        <div className="flex min-w-0 flex-col items-start gap-2">
          <Segmented label="Where it applies" name={`${id}-where`} value={b.applicability} options={WHERE} onChange={(v) => set({ applicability: v })} />
          {s.scope && b.applicability !== "scoped" && (
            <p className="text-xs text-fg-muted">Past answers say this only of {s.scope}.</p>
          )}
          {b.applicability === "unknown" && !!s.asked_about?.length && <p className="text-xs text-fg-muted">Customers asked this about {s.asked_about.join(" and ")}. Does it hold for everything?</p>}
          {b.applicability === "scoped" && <ScopePicker value={b.scope_ids} onChange={(scope_ids) => set({ scope_ids })} scopes={scopes} suggested={s.scope ?? null} canCreate={canCreateScopes} />}
          {b.applicability === "customer_specific" && (
            <Input
              aria-label="Customer it applies to"
              placeholder="Customer name"
              className="max-w-sm"
              value={customers}
              onChange={(e) => {
                setCustomers(e.target.value);
                set({ customer_refs: split(e.target.value) });
              }}
            />
          )}
        </div>
      </div>
      <div className={row}>
        <span className={name}>Who may see it</span>
        <div className="flex min-w-0 flex-col items-start gap-2">
          <Segmented
            label="Who may see it"
            name={`${id}-who`}
            value={b.disclosure}
            options={b.disclosure === "restricted" ? [...WHO, { value: "restricted" as const, label: "Restricted" }] : WHO}
            onChange={(v) => onChange({ ...c, shareable: false, body: { ...b, disclosure: v, nda_authorization: v === "nda" ? "any_customer_with_nda" : "unknown" } })}
          />
          {b.disclosure === "nda" && (
            <Select aria-label="Which customers under NDA" className="h-8 text-xs" value={b.nda_authorization} onChange={(e) => set({ nda_authorization: e.target.value as NdaRule })}>
              <option value="any_customer_with_nda">Any customer with an NDA</option>
              <option value="listed_customers">Only listed customers</option>
              <option value="case_by_case">Ask each time</option>
            </Select>
          )}
          {b.disclosure === "nda" && b.nda_authorization === "listed_customers" && (
            <Input
              aria-label="Customers who may see it"
              placeholder="Customer names, separated by commas"
              className="max-w-sm"
              value={listed}
              onChange={(e) => {
                setListed(e.target.value);
                set({ nda_customer_refs: split(e.target.value) });
              }}
            />
          )}
        </div>
      </div>
      {more && (
        <Field label="Limitation" hint="What it does not cover. Shown wherever the statement is used.">
          <Input value={b.limitations ?? ""} onChange={(e) => set({ limitations: e.target.value || null })} maxLength={2000} />
        </Field>
      )}
      {(!editing || !more) && (
        <div className="flex gap-4">
          {!editing && (
            <button type="button" onClick={onEdit} className={link}>
              Edit the wording
            </button>
          )}
          {!more && (
            <button type="button" onClick={() => setMore(true)} className={link}>
              Add a limitation
            </button>
          )}
        </div>
      )}
      {canApprove && (
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-border pt-3">
          <Checkbox label={`Accurate today${where(b, scopes)}`} checked={c.accurate} onChange={(e) => onChange({ ...c, accurate: e.target.checked })} />
          <Checkbox label={SHARE[b.disclosure]} checked={c.shareable} onChange={(e) => onChange({ ...c, shareable: e.target.checked })} />
          {gap && <span className="text-xs text-warning">{gap}</span>}
        </div>
      )}
      {!canApprove && gap && <span className="text-xs text-warning">{gap}</span>}
    </div>
  );
}

// --- One statement, with what supports it ---------------------------------------------------------------

const SWEEPING = /\b(all|any|every|always|never|no|none|entire|fully|universal(ly)?)\b/i;
const TIME: Record<string, string> = { planned: "A plan, not current practice", past: "Describes the past", dated: "Tied to a date" };
export const FATES: Record<Fate, string> = { history: "Not used", replaced: "Replaced", reject: "Wrong" };
const DECIDED: Record<string, string> = { accepted: "Used", edited_accepted: "Used, reworded", rejected: "Wrong", history_only: "Not used", deferred: "Later", open: "Open" };

/** What a reader should weigh before relying on a statement, as short remarks. */
function Remarks({ s }: { s: Statement }) {
  // Conflicts are shown by what stands beside this statement. "Every" or "never" matters only if it is still
  // in the wording: a source's sweeping words may not have made it into the suggestion.
  const flags = s.flags.filter((f) => FLAG_LABELS[f] && !["contradiction", "value_conflict", "overstatement"].includes(f) && (f !== "universal_claim" || (SWEEPING.test(s.text ?? "") && !s.notes?.some((n) => n.includes("no exceptions")))));
  return (
    <>
      {s.check && (
        <p className="flex items-start gap-1.5 text-sm text-warning">
          <AlertTriangle size={14} aria-hidden="true" className="mt-0.5 shrink-0" /> {s.check}
        </p>
      )}
      {(s.scope || (s.time && TIME[s.time]) || flags.length > 0) && (
        <p className="flex flex-wrap gap-1.5">
          {s.scope && <Badge>Only {s.scope}</Badge>}
          {s.time && TIME[s.time] && <Badge tone="warning">{TIME[s.time]}</Badge>}
          {flags.map((f) => (
            <Badge key={f} tone="warning" title="Seen in the wording, not confirmed">
              {FLAG_LABELS[f]}
            </Badge>
          ))}
        </p>
      )}
      {(s.notes ?? []).map((n) => (
        <p key={n} className="text-sm text-fg-muted">
          {n}
        </p>
      ))}
    </>
  );
}

export function StatementCard({
  s,
  index,
  rivals,
  most,
  choice,
  passedOver,
  onChange,
  menu,
  form,
}: {
  s: Statement;
  index: number;
  /** The other statements of this decision, for marking what differs. */
  rivals: string[];
  most: number;
  choice?: Choice;
  /** Another statement was picked, so this one needs a reason at most. */
  passedOver: boolean;
  onChange?: (c: Choice) => void;
  menu: (MenuItem | false | null | undefined)[];
  form: ReactNode;
}) {
  const alone = rivals.length === 0;
  const on = !!choice?.use;
  const id = useId();
  const card = useRef<HTMLLIElement>(null);
  const was = useRef(on);
  useEffect(() => {
    // Picking a statement opens its details: bring them into view.
    if (on && !was.current) card.current?.scrollIntoView({ block: "nearest" });
    was.current = on;
  }, [on]);
  if (s.hidden)
    return (
      <li className="rounded-lg border border-border bg-surface-sunken p-4 text-sm text-fg-muted">
        Restricted. Someone with restricted access has to decide this. It appears in {plural(s.questionnaires, "questionnaire")}.
      </li>
    );
  const support = (
    <p className="text-xs whitespace-nowrap text-fg-muted">
      <span className="font-medium text-fg tabular-nums">{s.questionnaires}</span> {s.questionnaires === 1 ? "questionnaire" : "questionnaires"}
      {s.newest && <> · last in {formatMonth(s.newest)}</>}
    </p>
  );
  return (
    <li ref={card} className={cn("scroll-my-4 rounded-lg border bg-surface", on && !alone ? "border-accent shadow-[inset_3px_0_0_var(--sqp-accent)]" : "border-border")}>
      <div className="flex flex-col gap-3 p-4">
        <div className="flex items-start gap-3">
          {!alone && choice && (
            <input
              type="checkbox"
              id={id}
              aria-describedby={`${id}-s`}
              className="mt-1 h-4 w-4 shrink-0 accent-[var(--sqp-accent)]"
              checked={on}
              onChange={(e) => onChange?.({ ...choice, use: e.target.checked })}
              title={index < 9 ? `Press ${index + 1}` : undefined}
            />
          )}
          <div className="min-w-0 flex-1">
            <label htmlFor={!alone && choice ? id : undefined} className={cn("block text-pretty text-fg", alone ? "text-lg leading-snug font-semibold" : "text-sm leading-relaxed font-medium", !alone && choice && "cursor-pointer")}>
              <Differing text={s.text ?? ""} others={rivals} />
            </label>
            <div id={`${id}-s`} className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
              {!alone && (
                <span aria-hidden="true" className="h-1.5 w-20 overflow-hidden rounded-full bg-surface-sunken">
                  <span className="block h-full rounded-full bg-fg-muted" style={{ width: `${Math.max(4, (100 * s.questionnaires) / Math.max(1, most))}%` }} />
                </span>
              )}
              {support}
              {!choice && s.status !== "open" && <Badge tone={s.item ? "success" : "neutral"}>{DECIDED[s.status]}</Badge>}
              {s.item && (
                <Link to={`/library?item=${s.item.id}`} className="rounded-sm text-xs text-fg-muted underline underline-offset-2 hover:text-fg">
                  {s.item.display_id} in the library
                </Link>
              )}
            </div>
          </div>
          <Menu trigger={<IconButton label={`More for statement ${index + 1}`} icon={<MoreHorizontal size={16} aria-hidden="true" />} />} items={menu} />
        </div>
        <div className={cn("flex flex-col gap-3", !alone && choice && "pl-7")}>
          <Remarks s={s} />
          <div>
            {s.reworded && s.status === "open" && <p className="mb-1 text-xs text-fg-muted">Worded by AI from these past answers. Check that it says no more than they do.</p>}
            <Evidence s={s} limit={alone ? SHOWN : 1} />
          </div>
          {choice && !on && passedOver && (
            <label className="w-32">
              <span className="sr-only">Why statement {index + 1} is not used</span>
              <Select className="h-7 text-xs" value={choice.fate} onChange={(e) => onChange?.({ ...choice, fate: e.target.value as Fate })}>
                {(Object.keys(FATES) as Fate[]).map((f) => (
                  <option key={f} value={f}>
                    {FATES[f]}
                  </option>
                ))}
              </Select>
            </label>
          )}
          {on && <div className={cn("mt-1", alone ? "border-t border-border pt-4" : "")}>{form}</div>}
        </div>
      </div>
    </li>
  );
}
