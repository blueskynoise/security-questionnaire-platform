import { ClipboardList, FileStack, Users } from "lucide-react";
import { Link } from "react-router-dom";
import type { SessionInfo } from "../lib/api";
import { can } from "../lib/session";

/** Fresh workspace: three starting paths, no example data or placeholder charts (04 §6). */
export function OverviewPage({ session }: { session: SessionInfo }) {
  const paths = [
    { icon: FileStack, title: "Import historical questionnaires", text: "Bring in past CSV questionnaires to find recurring answers. Available in M3.", to: "/imports" },
    { icon: ClipboardList, title: "Start a questionnaire", text: "Upload a customer's CSV template, answer and approve, and export it back in the same layout.", to: "/questionnaires" },
    ...(can.managePeople(session)
      ? [{ icon: Users, title: "Invite your team", text: "Add the people who answer, approve and advise.", to: "/settings/people" }]
      : []),
  ];
  return (
    <div className="mx-auto max-w-4xl">
      <h1 className="text-xl font-semibold text-fg">Overview</h1>
      <p className="mt-1 text-sm text-fg-muted">Nothing needs you yet. This workspace is empty until you add work.</p>
      <ul className="mt-6 grid gap-4 sm:grid-cols-3">
        {paths.map((p) => (
          <li key={p.title}>
            <Link to={p.to} className="flex h-full flex-col gap-2 rounded-lg border border-border bg-surface p-4 hover:border-accent">
              <p.icon size={20} aria-hidden="true" className="text-accent" />
              <span className="font-semibold text-fg">{p.title}</span>
              <span className="text-sm text-fg-muted">{p.text}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
