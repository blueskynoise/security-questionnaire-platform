import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Role, type SessionInfo } from "./api";

export const SESSION_KEY = ["session"] as const;

export function useSession() {
  return useQuery({ queryKey: SESSION_KEY, queryFn: () => api<SessionInfo>("/api/auth/session"), staleTime: 30_000 });
}

/** What this deployment calls itself: the branded product name, else the workspace name. */
export function productName(s: SessionInfo): string {
  return s.branding.product_name ?? s.workspace_name ?? "Security questionnaires";
}

export function useSetSession() {
  const qc = useQueryClient();
  return (s: SessionInfo) => qc.setQueryData(SESSION_KEY, s);
}

export function hasRole(session: SessionInfo | undefined, ...roles: Role[]): boolean {
  return !!session?.person && session.person.roles.some((r) => roles.includes(r));
}

// Mirrors the server policy for navigation only. The server remains the authority (deny by default).
export const can = {
  // Historical sources and unverified candidates need an explicit curation grant on top of the role
  // (M3.1); restricted content needs restricted access, for administrators too.
  readHistory: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver", "viewer") && !!s?.person?.curation_access,
  importHistory: (s?: SessionInfo) => hasRole(s, "admin", "compliance") && !!s?.person?.curation_access,
  /** The way to an import is shown to an administrator who still has to give themselves that grant: the page
   *  offers it there. Hidden, a new workspace would never say what it starts with. */
  reachImports: (s?: SessionInfo) => can.importHistory(s) || hasRole(s, "admin"),
  reviewCandidates: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver") && !!s?.person?.curation_access,
  runNormalization: (s?: SessionInfo) => hasRole(s, "admin", "compliance") && !!s?.person?.curation_access,
  markRestricted: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver") && !!s?.person?.curation_access,
  clearRestricted: (s?: SessionInfo) =>
    hasRole(s, "admin", "compliance") && !!s?.person?.curation_access && !!s?.person?.restricted_access,
  manageAi: (s?: SessionInfo) => hasRole(s, "admin", "compliance") && !!s?.person?.processing_access,
  readPeople: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver"),
  managePeople: (s?: SessionInfo) => hasRole(s, "admin"),
  readScopes: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver", "viewer"),
  manageScopes: (s?: SessionInfo) => hasRole(s, "admin", "compliance"),
  readSettings: (s?: SessionInfo) => hasRole(s, "admin", "compliance"),
  manageSettings: (s?: SessionInfo) => hasRole(s, "admin"),
  readAudit: (s?: SessionInfo) => hasRole(s, "admin"),
  readQuestionnaires: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver", "viewer"),
  manageQuestionnaires: (s?: SessionInfo) => hasRole(s, "admin", "compliance"),
  editAnswers: (s?: SessionInfo) => hasRole(s, "admin", "compliance"),
  approveAnswers: (s?: SessionInfo) => hasRole(s, "admin", "compliance", "approver"),
  acknowledgeValues: (s?: SessionInfo) => hasRole(s, "admin", "approver"),
  exportQuestionnaires: (s?: SessionInfo) => hasRole(s, "admin", "compliance"),
};
