import {
  Archive,
  BarChart3,
  ClipboardList,
  FileStack,
  Inbox,
  LayoutDashboard,
  ListChecks,
  MessagesSquare,
  Settings,
  type LucideIcon,
} from "lucide-react";
import type { SessionInfo } from "../../lib/api";
import { can, hasRole } from "../../lib/session";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Other addresses that belong to the same place. */
  also?: string[];
  /** Designed but not built (docs/09-roadmap.md). The address says so honestly; the sidebar leaves it out. */
  planned?: boolean;
  visible: (s: SessionInfo) => boolean;
}

const staff = (s: SessionInfo) => hasRole(s, "admin", "compliance", "approver", "viewer");

// Information architecture from 04 §3. SME-only users see a minimal set.
export const NAV: NavItem[] = [
  { label: "Overview", to: "/", icon: LayoutDashboard, visible: staff },
  { label: "Questionnaires", to: "/questionnaires", icon: ClipboardList, visible: staff },
  { label: "Review", to: "/review", icon: ListChecks, visible: can.readHistory },
  { label: "Answer library", to: "/library", icon: FileStack, visible: staff },
  // An administrator without the grant still finds the page, which offers it.
  { label: "Past answers", to: "/past-answers", icon: Archive, also: ["/imports"], visible: (s) => can.readHistory(s) || hasRole(s, "admin") },
  { label: "SME requests", to: "/sme-requests", icon: MessagesSquare, planned: true, visible: staff },
  { label: "My requests", to: "/my-requests", icon: Inbox, planned: true, visible: (s) => hasRole(s, "sme") && !staff(s) },
  { label: "Insights", to: "/insights", icon: BarChart3, planned: true, visible: staff },
  { label: "Settings", to: "/settings", icon: Settings, visible: () => true },
];

/** What this person can open. `built` leaves out planned areas, except the one page an SME-only user has. */
export function visibleNav(session: SessionInfo, { built }: { built: boolean }): NavItem[] {
  return NAV.filter((i) => i.visible(session) && !(built && i.planned && i.to !== "/my-requests"));
}
