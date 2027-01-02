import type { ColumnDef } from "@tanstack/react-table";
import { Plus, Trash2 } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { DisclosureBadge, EligibilityBadge, FreshnessBadge, StatusBadge, ANSWER_STATUS, KNOWLEDGE_STATUS, REQUEST_STATUS } from "../components/domain/Badges";
import { DataTable } from "../components/domain/DataTable";
import { DiffView, HistoricalAnswerCard, MetricTile, ProvenanceList, ValidationFlags } from "../components/domain/Evidence";
import { Badge } from "../components/ui/Badge";
import { Button, IconButton } from "../components/ui/Button";
import { Combobox } from "../components/ui/Combobox";
import { Alert, EmptyState, ErrorState, KeyboardHint, LoadingBlock, PermissionDenied, Skeleton, Spinner } from "../components/ui/Feedback";
import { Checkbox, Field, Input, Select, Textarea } from "../components/ui/Form";
import { Dialog, Sheet, Tooltip } from "../components/ui/Overlay";
import { Tabs } from "../components/ui/Tabs";
import { useToast } from "../components/ui/Toast";
import { ApiError } from "../lib/api";

// Synthetic sample content for demonstrating components only. It is never stored.
interface Row {
  id: string;
  name: string;
  status: string;
  updated: string;
}
const SAMPLE_ROWS: Row[] = Array.from({ length: 8 }, (_, i) => ({
  id: `R-${i + 1}`,
  name: `Sample item ${i + 1}`,
  status: ["open", "drafted", "needs_sme", "approved"][i % 4]!,
  updated: `2026-0${(i % 9) + 1}-1${i % 9}`,
}));
const MANY_ROWS: Row[] = Array.from({ length: 1000 }, (_, i) => ({ id: `V-${i + 1}`, name: `Virtualized row ${i + 1}`, status: "open", updated: "2026-01-01" }));

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3 border-b border-border pb-8">
      <h2 id={id} className="text-lg font-semibold text-fg">
        {title}
      </h2>
      {children}
    </section>
  );
}

export function GalleryPage() {
  const toast = useToast();
  const [dialog, setDialog] = useState(false);
  const [sheet, setSheet] = useState(false);
  const [tab, setTab] = useState("one");
  const [combo, setCombo] = useState<string | null>(null);
  const [comboOptions, setComboOptions] = useState([
    { value: "a", label: "Atlas" },
    { value: "b", label: "Beacon" },
  ]);
  const columns = useMemo<ColumnDef<Row, unknown>[]>(
    () => [
      { header: "ID", accessorKey: "id", cell: ({ getValue }) => <span className="font-mono text-xs">{getValue() as string}</span> },
      { header: "Name", accessorKey: "name" },
      { header: "Status", accessorKey: "status", cell: ({ getValue }) => <StatusBadge kind="answer" status={getValue() as string} /> },
      { header: "Updated", accessorKey: "updated" },
    ],
    [],
  );

  return (
    <div className="flex flex-col gap-8">
      <Alert tone="info">Every component in every state, in the current theme. Toggle the theme from the top bar. Sample content is synthetic and not stored.</Alert>

      <Section id="g-buttons" title="Buttons">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary">Primary</Button>
          <Button>Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger" icon={<Trash2 size={14} aria-hidden="true" />}>
            Danger
          </Button>
          <Button variant="primary" loading>
            Saving
          </Button>
          <Button disabled>Disabled</Button>
          <Button size="sm" icon={<Plus size={14} aria-hidden="true" />}>
            Small
          </Button>
          <IconButton label="Delete item" icon={<Trash2 size={16} />} />
          <KeyboardHint keys={["Ctrl", "⏎"]} />
        </div>
      </Section>

      <Section id="g-forms" title="Form controls">
        <div className="grid max-w-3xl gap-4 sm:grid-cols-2">
          <Field label="Text input" hint="Helper text explains the field.">
            <Input placeholder="Placeholder" />
          </Field>
          <Field label="Invalid input" error="This field needs a value.">
            <Input defaultValue="bad value" />
          </Field>
          <Field label="Disabled input">
            <Input disabled defaultValue="Read only" />
          </Field>
          <Field label="Select">
            <Select defaultValue="yes">
              <option value="yes">Yes</option>
              <option value="no">No</option>
              <option value="partial">Partial</option>
            </Select>
          </Field>
          <Field label="Textarea" className="sm:col-span-2">
            <Textarea defaultValue="Multiline answer text." />
          </Field>
          <Checkbox label="Checkbox" description="With a description." defaultChecked />
          <Checkbox label="Disabled checkbox" disabled />
          <Combobox
            label="Combobox with inline create"
            options={comboOptions}
            value={combo}
            onChange={setCombo}
            onCreate={(label) => {
              const v = `new-${comboOptions.length}`;
              setComboOptions([...comboOptions, { value: v, label }]);
              setCombo(v);
            }}
          />
        </div>
      </Section>

      <Section id="g-badges" title="Badges and status">
        <div className="flex flex-wrap gap-2">
          {(["neutral", "accent", "success", "warning", "danger", "info"] as const).map((t) => (
            <Badge key={t} tone={t}>
              {t}
            </Badge>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          {Object.keys(KNOWLEDGE_STATUS).map((s) => <StatusBadge key={s} kind="knowledge" status={s} />)}
          {Object.keys(ANSWER_STATUS).map((s) => <StatusBadge key={s} kind="answer" status={s} />)}
          {Object.keys(REQUEST_STATUS).map((s) => <StatusBadge key={s} kind="request" status={s} />)}
        </div>
        <div className="flex flex-wrap gap-2">
          <EligibilityBadge eligible />
          <EligibilityBadge eligible={false} reason="Review overdue" />
          <EligibilityBadge eligible={false} reason="Needs an NDA" />
          <EligibilityBadge eligible={false} reason="Sharing not decided" />
          {["external", "nda", "internal", "restricted", "unknown"].map((d) => <DisclosureBadge key={d} level={d} />)}
          <FreshnessBadge state="current" />
          <FreshnessBadge state="stale" />
          <FreshnessBadge state="unknown" />
        </div>
      </Section>

      <Section id="g-domain" title="Evidence and provenance">
        <div className="grid gap-4 lg:grid-cols-2">
          <ProvenanceList
            items={[
              { displayId: "KN-0007", label: "Workforce MFA statement", date: "2026-03-02", origin: "manual" },
              { displayId: "HIST-0412", label: "Sample historical answer", date: "2026-01-15", origin: "historical_import" },
            ]}
          />
          <ProvenanceList items={[]} />
          <HistoricalAnswerCard displayId="HIST-0412" date="2026-03" text="Yes, all users." conflicts={2} />
          <HistoricalAnswerCard displayId="HIST-0413" date="2026-02" text="MFA is enforced for workforce accounts." />
          <ValidationFlags
            flags={[
              { id: "1", severity: "hard", message: "Cites an item that is not eligible for this customer." },
              { id: "2", severity: "advisory", message: "Universal claim may not be supported by the cited knowledge." },
            ]}
          />
          <DiffView before="MFA is enforced for all users." after="MFA is enforced for all workforce accounts." />
        </div>
      </Section>

      <Section id="g-metrics" title="Metric tiles">
        <div className="grid gap-4 sm:grid-cols-3">
          <MetricTile label="Median elapsed time to completion" value="6.2 days" n={14} definition="Elapsed calendar time from upload to completion. Not effort." />
          <MetricTile label="Escalation rate (inferred)" value="18%" n={420} evidence="inferred" definition="Share of questions routed to an SME, inferred from routing events." />
          <MetricTile label="First-pass acceptance" definition="Share of drafts approved without substantive edits." unavailableReason="No completed live questionnaires yet." />
        </div>
      </Section>

      <Section id="g-overlays" title="Tabs, dialogs, sheets, tooltips and toasts">
        <Tabs
          label="Example tabs"
          value={tab}
          onChange={setTab}
          items={[
            { id: "one", label: "Knowledge" },
            { id: "two", label: "History" },
            { id: "three", label: "SME" },
          ]}
        >
          <p className="text-sm text-fg">Selected tab: {tab}. Use the arrow keys to move between tabs.</p>
        </Tabs>
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setDialog(true)}>Open dialog</Button>
          <Button onClick={() => setSheet(true)}>Open sheet</Button>
          <Tooltip content="Tooltips add detail; they never carry the only copy of information.">
            <Button variant="ghost">Hover or focus for a tooltip</Button>
          </Tooltip>
          <Button onClick={() => toast("Saved successfully.")}>Success toast</Button>
          <Button onClick={() => toast("Draft generation queued.", "info")}>Info toast</Button>
          <Button onClick={() => toast("Couldn't save. Nothing was changed.", "danger")}>Error toast</Button>
        </div>
        <Dialog open={dialog} onOpenChange={setDialog} title="Example dialog" description="Dialogs trap focus and close with Escape." footer={<Button variant="primary" onClick={() => setDialog(false)}>Done</Button>}>
          <p className="text-sm text-fg">Dialog content.</p>
        </Dialog>
        <Sheet open={sheet} onOpenChange={setSheet} title="Example sheet">
          <p className="text-sm text-fg">Sheets hold secondary detail, such as the evidence panel on narrow screens.</p>
        </Sheet>
      </Section>

      <Section id="g-states" title="Loading, empty, error, permission and alerts">
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="flex flex-col gap-2">
            <div className="flex items-center gap-2 text-sm text-fg">
              <Spinner /> Spinner
            </div>
            <Skeleton className="h-6 w-2/3" />
            <LoadingBlock label="Loading example" />
          </div>
          <EmptyState title="No questionnaires yet" description="Upload a customer's CSV template to start." action={<Button variant="primary">Start a questionnaire</Button>} />
          <ErrorState title="Couldn't save the answer" error={new ApiError(500, "server_error", "The server returned an error.")} saved="nothing" onRetry={() => toast("Retried.", "info")} />
          <ErrorState title="Connection lost" error={new ApiError(0, "network_error", "Couldn't reach the server.")} saved="unknown" />
          <PermissionDenied what="the audit log" />
          <div className="flex flex-col gap-2">
            <Alert tone="info" title="Information">Neutral guidance.</Alert>
            <Alert tone="success" title="Success">The import finished.</Alert>
            <Alert tone="warning" title="Warning">Template changed — revalidate.</Alert>
            <Alert tone="danger" title="Error">Export blocked by a hard validation failure.</Alert>
          </div>
        </div>
      </Section>

      <Section id="g-table" title="Data table">
        <DataTable
          label="Sample rows"
          data={SAMPLE_ROWS}
          columns={columns}
          getRowId={(r) => r.id}
          viewsKey="sqp-views-gallery"
          bulkActions={(sel, clear) => (
            <Button size="sm" onClick={() => { toast(`${sel.length} row(s) acted on.`, "info"); clear(); }}>
              Assign
            </Button>
          )}
        />
        <h3 className="text-sm font-semibold text-fg">Loading, empty and error</h3>
        <DataTable label="Loading rows" data={undefined} loading columns={columns} getRowId={(r) => r.id} />
        <DataTable label="Empty rows" data={[]} columns={columns} getRowId={(r) => r.id} empty={<EmptyState title="No rows" description="Rows appear here when there is data." />} />
        <DataTable label="Failed rows" data={undefined} error={new ApiError(500, "server_error", "The server returned an error.")} onRetry={() => toast("Retried.", "info")} columns={columns} getRowId={(r) => r.id} />
        <h3 className="text-sm font-semibold text-fg">Virtualized (1,000 rows)</h3>
        <DataTable label="Virtualized rows" data={MANY_ROWS} columns={columns} getRowId={(r) => r.id} />
      </Section>
    </div>
  );
}
