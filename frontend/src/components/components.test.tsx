import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { TooltipProvider } from "./ui/Overlay";
import { DisclosureBadge, EligibilityBadge, StatusBadge } from "./domain/Badges";
import { DataTable } from "./domain/DataTable";
import { diffWords, MetricTile, ValidationFlags } from "./domain/Evidence";
import { Combobox } from "./ui/Combobox";
import { Tabs } from "./ui/Tabs";
import { useState } from "react";

describe("badges carry text, not just color", () => {
  it("eligibility states the reason", () => {
    render(<EligibilityBadge eligible={false} reason="Review overdue" />);
    expect(screen.getByText("Can't be used: Review overdue")).toBeInTheDocument();
  });
  it("unknown disclosure falls back to an explicit label", () => {
    render(<DisclosureBadge level="something-new" />);
    expect(screen.getByText("Sharing not decided")).toBeInTheDocument();
  });
  it("unknown statuses still render their text", () => {
    render(<StatusBadge kind="answer" status="mystery" />);
    expect(screen.getByText("mystery")).toBeInTheDocument();
  });
});

describe("MetricTile", () => {
  const wrap = (ui: React.ReactNode) => render(<TooltipProvider>{ui}</TooltipProvider>);
  it("never shows 0 for an unavailable metric", () => {
    wrap(<MetricTile label="First-pass acceptance" definition="d" unavailableReason="No completed questionnaires yet." />);
    const tile = screen.getByRole("region", { name: "First-pass acceptance" });
    expect(within(tile).getByText("Unavailable")).toBeInTheDocument();
    expect(within(tile).queryByText("0")).toBeNull();
    expect(within(tile).queryByText(/n =/)).toBeNull();
  });
  it("shows n and the evidence level with a value", () => {
    wrap(<MetricTile label="Rate" value="18%" n={420} evidence="inferred" definition="d" />);
    expect(screen.getByText("n = 420")).toBeInTheDocument();
    expect(screen.getByText("Inferred")).toBeInTheDocument();
  });
});

describe("ValidationFlags", () => {
  it("distinguishes hard failures from advisory flags", () => {
    render(<ValidationFlags flags={[{ id: "1", severity: "hard", message: "A" }, { id: "2", severity: "advisory", message: "B" }]} />);
    expect(screen.getByText("Must fix:")).toBeInTheDocument();
    expect(screen.getByText("Advisory:")).toBeInTheDocument();
  });
});

describe("diffWords", () => {
  it("marks additions and deletions", () => {
    const parts = diffWords("MFA for all users", "MFA for all workforce accounts");
    expect(parts.filter((p) => p.op === "del").map((p) => p.text.trim())).toEqual(["users"]);
    expect(parts.filter((p) => p.op === "add").map((p) => p.text.trim())).toEqual(["workforce accounts"]);
  });
});

interface R {
  id: string;
  name: string;
}
const rows: R[] = [
  { id: "1", name: "Charlie" },
  { id: "2", name: "alpha" },
  { id: "3", name: "Bravo" },
];

describe("DataTable", () => {
  const cols = [{ header: "Name", accessorKey: "name" }];
  it("filters, sorts and selects with a bulk-action bar", async () => {
    const user = userEvent.setup();
    let acted: string[] = [];
    render(
      <DataTable<R>
        label="Things"
        data={rows}
        columns={cols}
        getRowId={(r) => r.id}
        bulkActions={(sel) => <button onClick={() => (acted = sel.map((s) => s.id))}>Act</button>}
      />,
    );
    await user.type(screen.getByRole("searchbox", { name: "Filter things" }), "br");
    expect(screen.getAllByRole("row")).toHaveLength(2); // header + Bravo
    await user.clear(screen.getByRole("searchbox", { name: "Filter things" }));
    await user.click(screen.getByRole("button", { name: /Name/ }));
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute("aria-sort", "ascending");
    await user.click(screen.getByRole("checkbox", { name: "Select row 3" }));
    expect(screen.getByRole("region", { name: "Bulk actions" })).toHaveTextContent("1 selected");
    await user.click(screen.getByRole("button", { name: "Act" }));
    expect(acted).toEqual(["3"]);
  });
  it("shows the error state with retry", () => {
    render(<DataTable<R> label="Things" data={undefined} error={new Error("boom")} onRetry={() => {}} columns={cols} getRowId={(r) => r.id} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load things");
    expect(screen.getByRole("button", { name: /Retry/ })).toBeInTheDocument();
  });
});

describe("DataTable render stability", () => {
  it("does not re-render forever when a parent re-renders with no data (regression)", async () => {
    const user = userEvent.setup();
    let headerRenders = 0;
    const cols = [{ id: "n", header: () => { headerRenders++; return "N"; }, accessorKey: "name" }];
    function Parent() {
      const [n, setN] = useState(0);
      return (
        <>
          <button onClick={() => setN(n + 1)}>bump</button>
          <DataTable<R> label="Rows" data={undefined} columns={cols} getRowId={(r) => r.id} />
        </>
      );
    }
    render(<Parent />);
    await user.click(screen.getByRole("button", { name: "bump" }));
    await new Promise((r) => setTimeout(r, 100));
    expect(headerRenders).toBeLessThan(10);
  });
});

describe("Combobox", () => {
  it("offers inline creation", async () => {
    const user = userEvent.setup();
    let created = "";
    render(<Combobox label="Parent" options={[{ value: "a", label: "Atlas" }]} value={null} onChange={() => {}} onCreate={(l) => (created = l)} />);
    await user.type(screen.getByRole("combobox", { name: "Parent" }), "Comet");
    await user.keyboard("{Enter}");
    expect(created).toBe("Comet");
  });
});

describe("Tabs", () => {
  function Harness() {
    const [v, setV] = useState("a");
    return <Tabs label="T" value={v} onChange={setV} items={[{ id: "a", label: "A" }, { id: "b", label: "B" }]}>{v}</Tabs>;
  }
  it("moves with arrow keys", async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.click(screen.getByRole("tab", { name: "A" }));
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "B" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveTextContent("b");
  });
});
