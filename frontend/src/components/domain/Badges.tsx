import { AlertTriangle, CheckCircle2, CircleDashed, Clock, Lock, ShieldQuestion } from "lucide-react";
import { Badge, type Tone } from "../ui/Badge";

type Status = { label: string; tone: Tone };

export const KNOWLEDGE_STATUS: Record<string, Status> = {
  draft: { label: "Draft", tone: "neutral" },
  approved: { label: "Approved", tone: "success" },
  retired: { label: "Retired", tone: "neutral" },
  superseded: { label: "Superseded", tone: "neutral" },
};
export const ANSWER_STATUS: Record<string, Status> = {
  open: { label: "Open", tone: "neutral" },
  drafted: { label: "Drafted", tone: "info" },
  needs_sme: { label: "Needs expert", tone: "warning" },
  approved: { label: "Approved", tone: "success" },
  not_applicable: { label: "Not applicable", tone: "neutral" },
  restricted: { label: "Restricted", tone: "warning" },
};
export const REQUEST_STATUS: Record<string, Status> = {
  open: { label: "Open", tone: "warning" },
  awaiting_reply: { label: "Awaiting reply", tone: "info" },
  answered: { label: "Answered", tone: "accent" },
  closed: { label: "Closed", tone: "neutral" },
};

export function StatusBadge({ kind, status }: { kind: "knowledge" | "answer" | "request"; status: string }) {
  const map = kind === "knowledge" ? KNOWLEDGE_STATUS : kind === "answer" ? ANSWER_STATUS : REQUEST_STATUS;
  const s = map[status] ?? { label: status, tone: "neutral" as Tone };
  return <Badge tone={s.tone}>{s.label}</Badge>;
}

/** Whether it may be used in an answer, with the reason when not (04 §2). */
export function EligibilityBadge({ eligible, reason }: { eligible: boolean; reason?: string }) {
  if (eligible) {
    return (
      <Badge tone="success" icon={<CheckCircle2 size={12} />}>
        Can be used
      </Badge>
    );
  }
  return (
    <Badge tone="warning" icon={<AlertTriangle size={12} />} title="Can't be used in an answer">
      Can't be used: {reason ?? "reason unknown"}
    </Badge>
  );
}

const DISCLOSURE: Record<string, Status & { icon: React.ReactNode }> = {
  external: { label: "Anyone", tone: "success", icon: <CheckCircle2 size={12} /> },
  nda: { label: "Under NDA", tone: "info", icon: <Lock size={12} /> },
  internal: { label: "Internal only", tone: "warning", icon: <Lock size={12} /> },
  restricted: { label: "Restricted", tone: "danger", icon: <Lock size={12} /> },
  unknown: { label: "Sharing not decided", tone: "warning", icon: <ShieldQuestion size={12} /> },
};

export function DisclosureBadge({ level }: { level: keyof typeof DISCLOSURE | string }) {
  const d = DISCLOSURE[level] ?? DISCLOSURE.unknown!;
  return (
    <Badge tone={d.tone} icon={d.icon}>
      {d.label}
    </Badge>
  );
}

export function FreshnessBadge({ state }: { state: "current" | "stale" | "unknown" }) {
  if (state === "current") return <Badge tone="success" icon={<Clock size={12} />}>Up to date</Badge>;
  if (state === "stale") return <Badge tone="warning" icon={<Clock size={12} />}>Review overdue</Badge>;
  return <Badge tone="neutral" icon={<CircleDashed size={12} />}>Never reviewed</Badge>;
}
