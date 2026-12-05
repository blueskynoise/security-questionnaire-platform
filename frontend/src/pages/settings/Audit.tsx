import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState } from "react";
import { DataTable } from "../../components/domain/DataTable";
import { Badge } from "../../components/ui/Badge";
import { PermissionDenied } from "../../components/ui/Feedback";
import { Select } from "../../components/ui/Form";
import { api, type AuditEvent, type SessionInfo } from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import { can } from "../../lib/session";

export function AuditPage({ session }: { session: SessionInfo }) {
  const [category, setCategory] = useState("audit");
  const q = useQuery({
    queryKey: ["audit", category],
    queryFn: () => api<{ items: AuditEvent[] }>(`/api/audit/events?limit=500${category ? `&category=${category}` : ""}`),
    enabled: can.readAudit(session),
  });
  const columns = useMemo<ColumnDef<AuditEvent, unknown>[]>(
    () => [
      { header: "When", accessorKey: "occurred_at", cell: ({ getValue }) => <span className="whitespace-nowrap tabular-nums">{formatDateTime(getValue() as string)}</span> },
      { header: "Event", accessorKey: "type", cell: ({ getValue }) => <span className="font-mono text-xs">{getValue() as string}</span> },
      { header: "Category", accessorKey: "category", cell: ({ getValue }) => <Badge tone={getValue() === "audit" ? "info" : "neutral"}>{getValue() as string}</Badge> },
      { header: "Actor", id: "actor", accessorFn: (e) => `${e.actor_type}${e.actor_id ? ` · ${e.actor_id.slice(0, 8)}` : ""}` },
      { header: "Subject", id: "subject", accessorFn: (e) => `${e.subject_type} · ${e.subject_id.slice(0, 12)}` },
      { header: "Details", id: "payload", accessorFn: (e) => JSON.stringify(e.payload), cell: ({ getValue }) => <code className="text-xs text-fg-muted">{getValue() as string}</code> },
    ],
    [],
  );
  if (!can.readAudit(session)) return <PermissionDenied what="the audit log" />;
  return (
    <DataTable
      label="Audit events"
      data={q.data?.items}
      loading={q.isLoading}
      error={q.error}
      onRetry={() => q.refetch()}
      columns={columns}
      getRowId={(e) => e.id}
      toolbar={
        <Select aria-label="Event category" className="h-8 w-40 text-xs" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="audit">Audit</option>
          <option value="operational">Operational</option>
          <option value="">All</option>
        </Select>
      }
    />
  );
}
