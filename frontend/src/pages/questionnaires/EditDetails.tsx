import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Button } from "../../components/ui/Button";
import { Alert } from "../../components/ui/Feedback";
import { Field, Input } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { api } from "../../lib/api";
import type { Questionnaire } from "../../lib/questionnaires";

/** yyyy-mm-dd where the reader is, as a date field needs it. */
function localDate(iso: string): string {
  const d = new Date(iso);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Title, customer and due date. The due date decides the order of the list and the overview. */
export function EditDetailsDialog({ questionnaire: q, onClose, onSaved }: { questionnaire: Questionnaire; onClose: () => void; onSaved: () => void }) {
  const original = { title: q.title, customer: q.customer_name ?? "", due: q.due_at ? localDate(q.due_at) : "" };
  const [form, setForm] = useState(original);
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, string | null> = {};
      if (form.title.trim() !== original.title) body.title = form.title.trim();
      if (form.customer.trim() !== original.customer) body.customer_name = form.customer.trim() || null;
      if (form.due !== original.due) body.due_at = form.due ? new Date(`${form.due}T00:00:00`).toISOString() : null;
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
