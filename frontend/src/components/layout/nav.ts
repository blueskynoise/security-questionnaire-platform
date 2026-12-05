import {
  BarChart3,
  ClipboardList,
  FileStack,
  Inbox,
  LayoutDashboard,
  ListChecks,
  MessagesSquare,
  Plug,
  Settings,
  Upload,
  type LucideIcon,
} from "lucide-react";
import type { SessionInfo } from "../../lib/api";
import { hasRole } from "../../lib/session";

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Milestone in which the area is built; until then it shows an honest placeholder. */
  plannedFor?: string;
  visible?: (s?: SessionInfo) => boolean;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

const staff = (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver", "viewer");

// Information architecture from 04 §3. SME-only users see a minimal set.
export const NAV: NavGroup[] = [
  {
    label: "Work",
    items: [
      { label: "Overview", to: "/", icon: LayoutDashboard, visible: staff },
      { label: "Questionnaires", to: "/questionnaires", icon: ClipboardList, plannedFor: "M2", visible: staff },
      { label: "Review queue", to: "/review", icon: ListChecks, plannedFor: "M4", visible: staff },
      { label: "SME requests", to: "/sme-requests", icon: MessagesSquare, plannedFor: "M6", visible: staff },
      { label: "My requests", to: "/my-requests", icon: Inbox, plannedFor: "M6", visible: (s) => hasRole(s, "sme") && !staff(s) },
    ],
  },
  {
    label: "Knowledge",
    items: [
      { label: "Corpus", to: "/corpus", icon: FileStack, plannedFor: "M4", visible: staff },
      { label: "Imports", to: "/imports", icon: Upload, plannedFor: "M3", visible: staff },
    ],
  },
  {
    label: "Insights",
    items: [{ label: "Insights", to: "/insights", icon: BarChart3, plannedFor: "M7", visible: staff }],
  },
  {
    label: "System",
    items: [
      { label: "Integrations", to: "/integrations", icon: Plug, plannedFor: "M5", visible: (s) => hasRole(s, "admin") },
      { label: "Settings", to: "/settings", icon: Settings },
    ],
  },
];

export function visibleNav(session?: SessionInfo): NavGroup[] {
  return NAV.map((g) => ({ ...g, items: g.items.filter((i) => !i.visible || i.visible(session)) })).filter(
    (g) => g.items.length > 0,
  );
}
