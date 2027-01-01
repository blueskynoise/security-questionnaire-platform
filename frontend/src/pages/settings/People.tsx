import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { UserPlus } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { DataTable } from "../../components/domain/DataTable";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Alert, EmptyState, PermissionDenied } from "../../components/ui/Feedback";
import { Checkbox, Field, Input } from "../../components/ui/Form";
import { Dialog, Sheet } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, newIdempotencyKey, type Person, type Role, type SessionInfo } from "../../lib/api";
import { ROLE_LABELS } from "../../lib/format";
import { can } from "../../lib/session";

const ROLES: Role[] = ["admin", "compliance", "approver", "sme", "viewer"];
const ROLE_HELP: Record<Role, string> = {
  admin: "Manages people, settings and integrations.",
  compliance: "Runs questionnaires and reviews SME input.",
  approver: "Approves answers and knowledge.",
  sme: "Answers questions from their area. No sign-in needed for Slack-only experts.",
  viewer: "Read-only access.",
};

export function PeoplePage({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people"), enabled: can.readPeople(session) });
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Person | null>(null);
  const manage = can.managePeople(session);

  const columns = useMemo<ColumnDef<Person, unknown>[]>(
    () => [
      {
        header: "Name",
        accessorKey: "display_name",
        cell: ({ row }) =>
          manage ? (
            <button type="button" className="font-medium text-fg hover:underline" onClick={() => setEditing(row.original)}>
              {row.original.display_name}
            </button>
          ) : (
            row.original.display_name
          ),
      },
      { header: "Email", accessorKey: "email", cell: ({ getValue }) => (getValue() as string | null) ?? <span className="text-fg-muted">—</span> },
      {
        header: "Roles",
        id: "roles",
        accessorFn: (p) => p.roles.join(" "),
        cell: ({ row }) => (
          <span className="flex flex-wrap gap-1">
            {row.original.roles.length ? row.original.roles.map((r) => <Badge key={r}>{ROLE_LABELS[r]}</Badge>) : <span className="text-fg-muted">No roles</span>}
          </span>
        ),
      },
      {
        header: "Sign-in",
        id: "login",
        accessorFn: (p) => (p.login_enabled ? "enabled" : "none"),
        cell: ({ row }) => (row.original.login_enabled ? <span>Can sign in</span> : <span className="text-fg-muted">No sign-in</span>),
      },
      {
        header: "Access",
        id: "access",
        accessorFn: (p) => `${p.curation_access ? "curation" : ""} ${p.restricted_access ? "restricted" : ""} ${p.processing_access ? "processing" : ""}`,
        cell: ({ row }) =>
          row.original.curation_access || row.original.restricted_access || row.original.processing_access ? (
            <span className="flex flex-wrap gap-1">
              {row.original.curation_access && <Badge>Curation</Badge>}
              {row.original.processing_access && <Badge tone="info">AI processing</Badge>}
              {row.original.restricted_access && <Badge tone="warning">Restricted</Badge>}
            </span>
          ) : (
            <span className="text-fg-muted">Standard</span>
          ),
      },
      {
        header: "Status",
        accessorKey: "status",
        cell: ({ row }) => (row.original.status === "active" ? <Badge tone="success">Active</Badge> : <Badge>Deactivated</Badge>),
      },
    ],
    [manage],
  );

  if (!can.readPeople(session)) return <PermissionDenied what="people" />;
  return (
    <>
      <p className="mb-5 max-w-2xl text-sm text-fg-muted">Everyone who answers, approves or advises. Experts who never sign in can be listed too.</p>
      <DataTable
        label="People"
        data={people.data}
        loading={people.isLoading}
        error={people.error}
        onRetry={() => people.refetch()}
        columns={columns}
        getRowId={(p) => p.id}
        viewsKey="sqp-views-people"
        onOpen={manage ? setEditing : undefined}
        empty={<EmptyState title="No people yet" description="Add the people who answer, approve and advise." />}
        toolbar={
          manage && (
            <Button variant="primary" size="sm" icon={<UserPlus size={14} aria-hidden="true" />} onClick={() => setCreating(true)}>
              Add person
            </Button>
          )
        }
      />
      {manage && (
        <PersonDialog
          open={creating}
          onOpenChange={setCreating}
          onSaved={() => {
            setCreating(false);
            void qc.invalidateQueries({ queryKey: ["people"] });
          }}
        />
      )}
      {manage && editing && (
        <EditPersonSheet
          person={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            void qc.invalidateQueries({ queryKey: ["people"] });
          }}
        />
      )}
    </>
  );
}

function RolePicker({ value, onChange }: { value: Role[]; onChange: (r: Role[]) => void }) {
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="mb-1 text-sm font-medium text-fg">Roles</legend>
      {ROLES.map((r) => (
        <Checkbox
          key={r}
          label={ROLE_LABELS[r]!}
          description={ROLE_HELP[r]}
          checked={value.includes(r)}
          onChange={(e) => onChange(e.target.checked ? [...value, r] : value.filter((x) => x !== r))}
        />
      ))}
    </fieldset>
  );
}

function PersonDialog({ open, onOpenChange, onSaved }: { open: boolean; onOpenChange: (o: boolean) => void; onSaved: () => void }) {
  const toast = useToast();
  const [form, setForm] = useState({ display_name: "", email: "", slack_user_id: "", roles: [] as Role[], login_enabled: false, initial_password: "" });
  // One key per create attempt: retries of the same submission replay; a new person gets a new key.
  const [key, setKey] = useState(newIdempotencyKey);
  const m = useMutation({
    mutationFn: () =>
      api<Person>("/api/people", {
        method: "POST",
        idempotencyKey: key,
        body: {
          display_name: form.display_name,
          email: form.email || null,
          slack_user_id: form.slack_user_id || null,
          roles: form.roles,
          login_enabled: form.login_enabled,
          initial_password: form.login_enabled ? form.initial_password : null,
        },
      }),
    onSuccess: (p) => {
      toast(`${p.display_name} added.`);
      setKey(newIdempotencyKey());
      setForm({ display_name: "", email: "", slack_user_id: "", roles: [], login_enabled: false, initial_password: "" });
      onSaved();
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate();
  };
  const err = m.error instanceof ApiError ? m.error : null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Add person" description="People without sign-in can still be routed SME questions." wide>
      <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-4">
          <Field label="Name">
            <Input required value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
          </Field>
          <Field label="Email" hint="Required for sign-in.">
            <Input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
          </Field>
          <Field label="Slack user ID" hint="Optional. For reaching them in Slack once it's connected.">
            <Input value={form.slack_user_id} onChange={(e) => setForm({ ...form, slack_user_id: e.target.value })} />
          </Field>
          <Checkbox label="Can sign in" checked={form.login_enabled} onChange={(e) => setForm({ ...form, login_enabled: e.target.checked })} />
          {form.login_enabled && (
            <Field label="Temporary password" hint="They must replace it at first sign-in.">
              <Input type="password" autoComplete="new-password" value={form.initial_password} onChange={(e) => setForm({ ...form, initial_password: e.target.value })} />
            </Field>
          )}
        </div>
        <RolePicker value={form.roles} onChange={(roles) => setForm({ ...form, roles })} />
        {err && (
          <div className="sm:col-span-2">
            <Alert tone="danger">{err.code === "validation_error" ? "Check the highlighted fields: a valid email and a name are needed." : err.message}</Alert>
          </div>
        )}
        <div className="flex justify-end gap-2 sm:col-span-2">
          <Button onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={m.isPending}>
            Add person
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function EditPersonSheet({ person, onClose, onSaved }: { person: Person; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const [roles, setRoles] = useState<Role[]>(person.roles);
  const [name, setName] = useState(person.display_name);
  const [loginEnabled, setLoginEnabled] = useState(person.login_enabled);
  const [curation, setCuration] = useState(person.curation_access);
  const [restricted, setRestricted] = useState(person.restricted_access);
  const [processing, setProcessing] = useState(person.processing_access);
  const [resetPassword, setResetPassword] = useState("");
  const m = useMutation({
    mutationFn: (patch: Record<string, unknown>) => api<Person>(`/api/people/${person.id}`, { method: "PATCH", body: patch }),
    onSuccess: (p) => {
      toast(`${p.display_name} updated.`);
      onSaved();
    },
  });
  const err = m.error instanceof ApiError ? m.error : null;
  const save = (e: FormEvent) => {
    e.preventDefault();
    const patch: Record<string, unknown> = {
      display_name: name,
      roles,
      login_enabled: loginEnabled,
      curation_access: curation,
      restricted_access: restricted,
      processing_access: processing,
    };
    if (resetPassword) patch.reset_password = resetPassword;
    m.mutate(patch);
  };
  return (
    <Sheet open onOpenChange={(o) => !o && onClose()} title={person.display_name}>
      <form onSubmit={save} className="flex flex-col gap-4">
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <RolePicker value={roles} onChange={setRoles} />
        <Checkbox label="Can sign in" checked={loginEnabled} onChange={(e) => setLoginEnabled(e.target.checked)} />
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-sm font-medium text-fg">Explicit access (no role grants these)</legend>
          <Checkbox
            label="Historical curation: past questionnaires and unverified candidates"
            checked={curation}
            onChange={(e) => setCuration(e.target.checked)}
          />
          <Checkbox
            label="Restricted content: sensitive, customer-specific or unclassified material"
            checked={restricted}
            onChange={(e) => setRestricted(e.target.checked)}
          />
          <Checkbox
            label="AI processing: administer which providers and data external AI may use"
            checked={processing}
            onChange={(e) => setProcessing(e.target.checked)}
          />
        </fieldset>
        <Field label="Set a temporary password" hint="Signs them out everywhere; they choose a new one at next sign-in.">
          <Input type="password" autoComplete="new-password" value={resetPassword} onChange={(e) => setResetPassword(e.target.value)} />
        </Field>
        {err && <Alert tone="danger">{err.message}</Alert>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" loading={m.isPending}>
            Save changes
          </Button>
          {person.status === "active" ? (
            <Button variant="danger" onClick={() => m.mutate({ status: "deactivated" })}>
              Deactivate
            </Button>
          ) : (
            <Button onClick={() => m.mutate({ status: "active" })}>Reactivate</Button>
          )}
        </div>
      </form>
    </Sheet>
  );
}
