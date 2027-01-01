import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Button } from "../../components/ui/Button";
import { Alert } from "../../components/ui/Feedback";
import { Field, Input, Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { api, type Scope } from "../../lib/api";
import type { Questionnaire } from "../../lib/questionnaires";
import { can, useSession } from "../../lib/session";

/** yyyy-mm-dd where the reader is, as a date field needs it. */
function localDate(iso: string): string {
  const d = new Date(iso);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/**
 * Title, customer and due date, plus what decides which approved knowledge may be used here: whether an
 * NDA is in place and which products or other scopes the questionnaire is about. The due date decides
 * the order of the list and the overview.
 */
export function EditDetailsDialog({ questionnaire: q, onClose, onSaved }: { questionnaire: Questionnaire; onClose: () => void; onSaved: () => void }) {
  const { data: session } = useSession();
  const original = {
    title: q.title,
    customer: q.customer_name ?? "",
    due: q.due_at ? localDate(q.due_at) : "",
    nda: q.nda_in_place,
    scopes: q.scope_ids ?? [],
  };
  const [form, setForm] = useState(original);
  const scopes = useQuery({ queryKey: ["scopes"], queryFn: () => api<Scope[]>("/api/scopes"), enabled: can.readScopes(session) });
  const active = (scopes.data ?? []).filter((s) => s.status === "active" || form.scopes.includes(s.id));
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, string | string[] | null> = {};
      if (form.title.trim() !== original.title) body.title = form.title.trim();
      if (form.customer.trim() !== original.customer) body.customer_name = form.customer.trim() || null;
      if (form.due !== original.due) body.due_at = form.due ? new Date(`${form.due}T00:00:00`).toISOString() : null;
      if (form.nda !== original.nda) body.nda_in_place = form.nda;
      if ([...form.scopes].sort().join() !== [...original.scopes].sort().join()) body.scope_ids = form.scopes;
      return Object.keys(body).length ? api(`/api/questionnaires/${q.id}`, { method: "PATCH", body }) : Promise.resolve(null);
    },
    onSuccess: onSaved,
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (form.title.trim()) save.mutate();
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title="Edit details">
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Field label="Title">
          <Input required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </Field>
        <Field label="Customer">
          <Input value={form.customer} onChange={(e) => setForm({ ...form, customer: e.target.value })} />
        </Field>
        <Field label="Due date">
          <Input type="date" value={form.due} onChange={(e) => setForm({ ...form, due: e.target.value })} />
        </Field>
        <Field label="NDA with this customer" hint="Knowledge approved for customers under NDA is offered only when this is Yes.">
          <Select value={form.nda} onChange={(e) => setForm({ ...form, nda: e.target.value })}>
            <option value="unknown">Not known</option>
            <option value="yes">Yes, an NDA is in place</option>
            <option value="no">No NDA</option>
          </Select>
        </Field>
        {can.readScopes(session) && (
          <fieldset>
            <legend className="text-sm font-medium text-fg">What this questionnaire covers</legend>
            <p className="mt-0.5 text-xs text-fg-muted">
              Knowledge that applies only to certain products or teams is offered only when every scope ticked here is one it covers.
              With nothing ticked, only general knowledge is used.
            </p>
            {active.length === 0 ? (
              <p className="mt-1 text-xs text-fg-muted">No scopes are defined. Add them under Settings → Scopes.</p>
            ) : (
              <div className="mt-2 flex flex-wrap gap-3">
                {active.map((s) => (
                  <label key={s.id} className="flex items-center gap-1.5 text-sm text-fg">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-[var(--sqp-accent)]"
                      checked={form.scopes.includes(s.id)}
                      onChange={(e) => setForm({ ...form, scopes: e.target.checked ? [...form.scopes, s.id] : form.scopes.filter((x) => x !== s.id) })}
                    />
                    {s.name}
                  </label>
                ))}
              </div>
            )}
          </fieldset>
        )}
        {save.error && <Alert tone="danger">{save.error.message} Nothing was saved.</Alert>}
        <div className="mt-1 flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" loading={save.isPending} disabled={!form.title.trim()}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
