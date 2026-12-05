import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Role, type SessionInfo } from "./api";

export const SESSION_KEY = ["session"] as const;

export function useSession() {
  return useQuery({ queryKey: SESSION_KEY, queryFn: () => api<SessionInfo>("/api/auth/session"), staleTime: 30_000 });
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
