import { useCallback } from "react";
import { NavLink, useSearchParams } from "react-router-dom";
import { GrantGate } from "../../components/GrantGate";
import { PageHeader } from "../../components/ui/Page";
import type { SessionInfo } from "../../lib/api";
import { cn } from "../../lib/cn";
import { can } from "../../lib/session";
import { usePageTitle } from "../../lib/title";
import { Analysis } from "./Analysis";
import { HistorySearch } from "./HistorySearch";

const PLACES = [
  { to: "/past-answers", label: "Search" },
  { to: "/imports", label: "Imports" },
  { to: "/past-answers/analysis", label: "Analysis history" },
];

/** The three sides of past answers: finding them, bringing them in, and what was made of them. */
export function PastAnswersTabs() {
  return (
    <nav aria-label="Past answers" className="flex gap-1 border-b border-border">
      {PLACES.map((p) => (
        <NavLink
          key={p.to}
          to={p.to}
          end
          className={({ isActive }) => cn("-mb-px border-b-2 px-3 py-2 text-sm font-medium whitespace-nowrap", isActive ? "border-accent text-fg" : "border-transparent text-fg-muted hover:text-fg")}
        >
          {p.label}
        </NavLink>
      ))}
    </nav>
  );
}

export function PastAnswersPage({ session, place }: { session: SessionInfo; place: "search" | "analysis" }) {
  const [params, setParams] = useSearchParams();
  usePageTitle(place === "search" ? "Past answers" : "Analysis history");
  const put = useCallback(
    (key: string, value: string | null) =>
      setParams(
        (p) => {
          const n = new URLSearchParams(p);
          if (value) n.set(key, value);
          else n.delete(key);
          if (key !== "said") n.delete("said"); // another search has other results
          return n;
        },
        { replace: true },
      ),
    [setParams],
  );
  if (!can.readHistory(session)) return <GrantGate grant="curation_access" session={session} />;
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <PageHeader title="Past answers" description="Everything you have told customers before. A record of what was said, not of what is true today." />
      <PastAnswersTabs />
      {place === "search" ? <HistorySearch session={session} state={{ query: params.get("q") ?? "", rare: params.get("show") === "rare", from: params.get("from"), said: params.get("said") }} onChange={put} /> : <Analysis session={session} />}
    </div>
  );
}
