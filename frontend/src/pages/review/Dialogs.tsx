import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { Button } from "../../components/ui/Button";
import { Alert, LoadingBlock } from "../../components/ui/Feedback";
import { Checkbox, Field, Input, Select, Textarea } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { peopleQuery, type SessionInfo } from "../../lib/api";
import { formatMonth, plural } from "../../lib/format";
import { HISTORY_KEY, historyApi } from "../../lib/history";
import { questionFor, type TopicDetail } from "../../lib/review";
import { can } from "../../lib/session";

/** Waiting for someone. The app sends nothing: it writes the question and remembers who was asked. */
export function AskDialog({ t, session, busy, onClose, onAsk }: { t: TopicDetail; session: SessionInfo; busy: boolean; onClose: () => void; onAsk: (person: string | null, note: string | null) => void }) {
  const people = useQuery({ ...peopleQuery, enabled: can.readPeople(session) });
  // Until it is known who has an account, nobody types into a field that is about to become a list.
  const known = !can.readPeople(session) || !people.isPending;
  const [person, setPerson] = useState(t.asked_id ?? "");
  const [who, setWho] = useState("");
  const [text, setText] = useState(() => t.note ?? questionFor(t));
  const [copied, setCopied] = useState(false);
  const others = (people.data ?? []).filter((p) => p.status === "active" && p.id !== session.person?.id);
  const note = [person || !who.trim() ? null : `Asked ${who.trim()}.`, text.trim()].filter(Boolean).join("\n\n");
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Ask someone who knows"
      description="Copy the question into a message. This decision then waits under Waiting until you have the answer."
      wide
      footer={
        <>
          <Button
            icon={copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
            onClick={() => void navigator.clipboard?.writeText(text).then(() => setCopied(true))}
          >
            {copied ? "Copied" : "Copy the question"}
          </Button>
          <Button variant="primary" loading={busy} disabled={!person && !note} onClick={() => onAsk(person || null, note || null)}>
            Wait for the answer
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-4">
        {others.length > 0 && (
          <Field label="Whom are you asking?">
            <Select value={person} onChange={(e) => setPerson(e.target.value)}>
              <option value="">Someone without an account</option>
              {others.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {!person && (
          <Field label={others.length ? "Their name" : "Whom are you asking?"}>
            <Input value={who} onChange={(e) => setWho(e.target.value)} maxLength={200} placeholder={known ? "e.g. the infrastructure lead" : "Loading people…"} disabled={!known} />
          </Field>
        )}
        <Field label="Question">
          <Textarea rows={9} value={text} maxLength={1700} onChange={(e) => setText(e.target.value)} />
        </Field>
      </div>
    </Dialog>
  );
}

/** For a statement that gathered past answers which say different things. */
export function SplitDialog({ id, onClose, onDone }: { id: string; onClose: () => void; onDone: () => void }) {
  const c = useQuery({ queryKey: [...HISTORY_KEY, "candidate", id], queryFn: () => historyApi.candidate(id), gcTime: 0 });
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const split = useMutation({ mutationFn: () => historyApi.split(id, { sources: [...picked], revision: c.data!.revision }), onSuccess: onDone });
  const all = c.data?.sources ?? [];
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title="Split off past answers"
      description="Tick the ones that say something different. They become a separate statement in this decision."
      wide
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!picked.size || picked.size === all.length} loading={split.isPending} onClick={() => split.mutate()}>
            Split off {picked.size || ""}
          </Button>
        </>
      }
    >
      {c.isLoading && <LoadingBlock label="Loading past answers" />}
      {(c.error ?? split.error) && <Alert tone="danger">{(c.error ?? split.error)!.message}</Alert>}
      <div className="flex flex-col gap-2">
        {all.map((s) => {
          const key = `${s.hist_id}#${s.sentence_index}`;
          return (
            <Checkbox
              key={key}
              label={s.claim ?? "Restricted"}
              description={[s.customer, s.date && formatMonth(s.date), s.hist_id].filter(Boolean).join(" · ")}
              checked={picked.has(key)}
              onChange={(e) =>
                setPicked((p) => {
                  const n = new Set(p);
                  if (e.target.checked) n.add(key);
                  else n.delete(key);
                  return n;
                })
              }
            />
          );
        })}
      </div>
      {all.length > 0 && picked.size === all.length && <p className="mt-3 text-xs text-warning">Leave at least one of the {plural(all.length, "past answer")} behind.</p>}
    </Dialog>
  );
}

/** Restricting is open to every reviewer. Lifting a restriction needs restricted access and a reason. */
export function RestrictDialog<R>({ on, run, onClose, onDone }: { on: boolean; run: (reason: string) => Promise<R>; onClose: () => void; onDone: (r: R) => void }) {
  const [reason, setReason] = useState("");
  const m = useMutation({ mutationFn: () => run(reason.trim()), onSuccess: onDone });
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && onClose()}
      title={on ? "Mark as restricted" : "Lift the restriction"}
      description={on ? "Only people with restricted access will see it, and AI never reads it." : "Everyone who reviews past answers will see it. Say why that is safe."}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant={on ? "primary" : "danger"} disabled={!on && !reason.trim()} loading={m.isPending} onClick={() => m.mutate()}>
            {on ? "Mark as restricted" : "Lift the restriction"}
          </Button>
        </>
      }
    >
      <Field label={on ? "Why (optional)" : "Why is it safe?"}>
        <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} />
      </Field>
      {m.error && (
        <div className="mt-3">
          <Alert tone="danger">{m.error.message}</Alert>
        </div>
      )}
    </Dialog>
  );
}
