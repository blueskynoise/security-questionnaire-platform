import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useMemo, useState } from "react";
import { DataTable } from "../../components/domain/DataTable";
import { PermissionDenied } from "../../components/ui/Feedback";
import { Segmented } from "../../components/ui/Page";
import { api, type AuditEvent, type Person, type SessionInfo } from "../../lib/api";
import { formatDateTime } from "../../lib/format";
import type { Questionnaire } from "../../lib/questionnaires";
import { can } from "../../lib/session";
import { QUESTIONNAIRES_KEY } from "../questionnaires/List";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;
const ACRONYMS: Record<string, string> = { sme: "SME", id: "ID", sha256: "SHA-256", csv: "CSV" };

/** Events whose code reads badly as words. */
const EVENT_LABELS: Record<string, string> = {
  "auth.login_succeeded": "Signed in",
  "auth.login_failed": "Sign-in failed",
  "auth.logout": "Signed out",
};

/** "sign_in.failed" → "Sign in failed". */
function words(code: string): string {
  const text = code
    .split(/[._\s]+/)
    .map((w) => ACRONYMS[w] ?? w)
    .join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function value(v: unknown): string {
  if (v === null || v === undefined || v === "") return "none";
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (Array.isArray(v)) return v.length ? v.map(value).join(", ") : "none";
  if (typeof v === "object")
    return Object.entries(v)
      .map(([k, x]) => `${words(k).toLowerCase()} ${value(x)}`)
      .join(", ");
  const s = String(v);
  return UUID.test(s) ? s.slice(0, 8) : s;
}

const CATEGORIES = [
  { value: "audit", label: "Audit" },
  { value: "operational", label: "Operational" },
  { value: "", label: "All" },
];

export function AuditPage({ session }: { session: SessionInfo }) {
  const [category, setCategory] = useState("audit");
  const q = useQuery({
    queryKey: ["audit", category],
    queryFn: () => api<{ items: AuditEvent[] }>(`/api/audit/events?limit=500${category ? `&category=${category}` : ""}`),
    enabled: can.readAudit(session),
  });
  // Names for the ids in the events. The log itself stores only ids.
  const people = useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/people"), enabled: can.readPeople(session) });
  const questionnaires = useQuery({
    queryKey: QUESTIONNAIRES_KEY,
    queryFn: () => api<Questionnaire[]>("/api/questionnaires"),
    enabled: can.readQuestionnaires(session),
  });
  const columns = useMemo<ColumnDef<AuditEvent, unknown>[]>(() => {
    const names = new Map<string, string>([
      ...(people.data ?? []).map((p) => [p.id, p.display_name] as const),
      ...(questionnaires.data ?? []).map((x) => [x.id, x.title] as const),
    ]);
    return [
      { header: "When", accessorKey: "occurred_at", cell: ({ getValue }) => <span className="whitespace-nowrap text-fg-muted tabular-nums">{formatDateTime(getValue() as string)}</span> },
      {
        header: "Event",
        accessorKey: "type",
        cell: ({ getValue }) => (
          <span className="block whitespace-nowrap">
            <span className="block font-medium">{EVENT_LABELS[getValue() as string] ?? words(getValue() as string)}</span>
            <code className="block font-mono text-2xs text-fg-muted">{getValue() as string}</code>
          </span>
        ),
      },
      {
        header: "By",
        id: "actor",
        accessorFn: (e) => (e.actor_id ? (names.get(e.actor_id) ?? `${words(e.actor_type)} ${e.actor_id.slice(0, 8)}`) : words(e.actor_type)),
      },
      {
        header: "About",
        id: "subject",
        accessorFn: (e) => `${words(e.subject_type)}: ${names.get(e.subject_id) ?? e.subject_id.slice(0, 8)}`,
        cell: ({ row, getValue }) => <span title={row.original.subject_id}>{getValue() as string}</span>,
      },
      {
        header: "Details",
        id: "payload",
        accessorFn: (e) =>
          Object.entries(e.payload)
            .map(([k, v]) => `${words(k)}: ${value(v)}`)
            .join(" · "),
        cell: ({ row, getValue }) => (
          <span className="line-clamp-2 max-w-md text-xs break-words text-fg-muted" title={JSON.stringify(row.original.payload, null, 2)}>
            {getValue() as string}
          </span>
        ),
      },
    ];
  }, [people.data, questionnaires.data]);
  if (!can.readAudit(session)) return <PermissionDenied what="the audit log" />;
  return (
    <>
      <p className="mb-5 max-w-2xl text-sm text-fg-muted">Who did what, and when. Records can't be edited or removed here.</p>
      <DataTable
        label="Audit events"
        data={q.data?.items}
        loading={q.isLoading}
        error={q.error}
        onRetry={() => q.refetch()}
        columns={columns}
        getRowId={(e) => e.id}
        toolbar={<Segmented label="Event category" name="category" value={category} options={CATEGORIES} onChange={setCategory} />}
      />
    </>
  );
}
