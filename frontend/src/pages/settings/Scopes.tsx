import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { Plus } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { DataTable } from "../../components/domain/DataTable";
import { Badge } from "../../components/ui/Badge";
import { Button } from "../../components/ui/Button";
import { Combobox } from "../../components/ui/Combobox";
import { Alert, EmptyState, PermissionDenied } from "../../components/ui/Feedback";
import { Field, Input, Select } from "../../components/ui/Form";
import { Dialog } from "../../components/ui/Overlay";
import { useToast } from "../../components/ui/Toast";
import { api, ApiError, newIdempotencyKey, type Scope, type ScopeKind, type SessionInfo } from "../../lib/api";
import { plural, SCOPE_KIND_LABELS } from "../../lib/format";
import { can } from "../../lib/session";

export function ScopesPage({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  const toast = useToast();
  const scopes = useQuery({ queryKey: ["scopes"], queryFn: () => api<Scope[]>("/api/scopes"), enabled: can.readScopes(session) });
  const [creating, setCreating] = useState(false);
  const manage = can.manageScopes(session);
  const byId = useMemo(() => new Map((scopes.data ?? []).map((s) => [s.id, s])), [scopes.data]);
  const archive = useMutation({
    mutationFn: (ids: string[]) => Promise.all(ids.map((id) => api(`/api/scopes/${id}`, { method: "PATCH", body: { status: "archived" } }))),
    onSuccess: (_d, ids) => {
      toast(`${plural(ids.length, "scope")} archived.`);
      void qc.invalidateQueries({ queryKey: ["scopes"] });
    },
    onError: (e) => toast(e.message, "danger"),
  });

  const columns = useMemo<ColumnDef<Scope, unknown>[]>(
    () => [
      { header: "Name", accessorKey: "name", cell: ({ getValue }) => <span className="font-medium">{getValue() as string}</span> },
      { header: "Kind", accessorKey: "kind", cell: ({ getValue }) => SCOPE_KIND_LABELS[getValue() as string] },
      {
        header: "Parent",
        id: "parent",
        accessorFn: (s) => (s.parent_id ? (byId.get(s.parent_id)?.name ?? "") : ""),
        cell: ({ getValue }) => (getValue() as string) || <span className="text-fg-muted">—</span>,
      },
      { header: "Status", accessorKey: "status", cell: ({ getValue }) => (getValue() === "active" ? <Badge tone="success">Active</Badge> : <Badge>Archived</Badge>) },
    ],
    [byId],
  );

  if (!can.readScopes(session)) return <PermissionDenied what="scopes" />;
  return (
    <>
      <p className="mb-5 max-w-2xl text-sm text-fg-muted">
        Products, teams and services that knowledge can apply to. Add them as you meet them; nothing is pre-filled.
      </p>
      <DataTable
        label="Scopes"
        data={scopes.data}
        loading={scopes.isLoading}
        error={scopes.error}
        onRetry={() => scopes.refetch()}
        columns={columns}
        getRowId={(s) => s.id}
        viewsKey="sqp-views-scopes"
        empty={<EmptyState title="No scopes yet" description="Add a product, team or service when a questionnaire needs it." />}
        bulkActions={
          manage
            ? (selected, clear) => (
                <Button size="sm" onClick={() => archive.mutate(selected.map((s) => s.id), { onSuccess: clear })} loading={archive.isPending}>
                  Archive
                </Button>
              )
            : undefined
        }
        toolbar={
          manage && (
            <Button variant="primary" size="sm" icon={<Plus size={14} aria-hidden="true" />} onClick={() => setCreating(true)}>
              Add scope
            </Button>
          )
        }
      />
      {manage && (
        <ScopeDialog
          open={creating}
          onOpenChange={setCreating}
          scopes={scopes.data ?? []}
          onSaved={() => {
            setCreating(false);
            void qc.invalidateQueries({ queryKey: ["scopes"] });
          }}
        />
      )}
    </>
  );
}

function ScopeDialog({ open, onOpenChange, scopes, onSaved }: { open: boolean; onOpenChange: (o: boolean) => void; scopes: Scope[]; onSaved: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [kind, setKind] = useState<ScopeKind>("product");
  const [name, setName] = useState("");
  const [parent, setParent] = useState<string | null>(null);
  const [key, setKey] = useState(newIdempotencyKey);
  const create = (body: { kind: ScopeKind; name: string; parent_id: string | null }, idem: string) =>
    api<Scope>("/api/scopes", { method: "POST", idempotencyKey: idem, body });
  const m = useMutation({
    mutationFn: () => create({ kind, name, parent_id: parent }, key),
    onSuccess: (s) => {
      toast(`${s.name} added.`);
      setName("");
      setParent(null);
      setKey(newIdempotencyKey());
      onSaved();
    },
  });
  const createParent = useMutation({
    mutationFn: (label: string) => create({ kind: "business_unit", name: label, parent_id: null }, newIdempotencyKey()),
    onSuccess: (s) => {
      setParent(s.id);
      void qc.invalidateQueries({ queryKey: ["scopes"] });
    },
    onError: (e) => toast(e.message, "danger"),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate();
  };
  const err = m.error instanceof ApiError ? m.error : null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Add scope">
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Field label="Kind">
          <Select value={kind} onChange={(e) => setKind(e.target.value as ScopeKind)}>
            {Object.entries(SCOPE_KIND_LABELS).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Name">
          <Input required value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Combobox
          label="Parent (optional)"
          options={scopes.filter((s) => s.status === "active").map((s) => ({ value: s.id, label: `${s.name} · ${SCOPE_KIND_LABELS[s.kind]}` }))}
          value={parent}
          onChange={setParent}
          onCreate={(label) => createParent.mutate(label)}
        />
        {err && <Alert tone="danger">{err.message}</Alert>}
        <div className="flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" variant="primary" loading={m.isPending}>
            Add scope
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
