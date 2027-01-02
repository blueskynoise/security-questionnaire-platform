import { useMutation, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { api, type SessionInfo } from "../lib/api";
import { hasRole } from "../lib/session";
import { Button } from "./ui/Button";
import { Alert, PermissionDenied } from "./ui/Feedback";

const GRANTS = {
  processing_access: {
    what: "AI settings",
    title: "You don't have AI settings access yet",
    text: "Deciding what AI may read is a separate permission that no role includes. As an administrator you can give it to yourself. The change is recorded in the audit log.",
  },
  curation_access: {
    what: "past answers",
    title: "You don't have access to past answers yet",
    text: "Past questionnaires can hold other customers' details, so reading them is a separate permission that no role includes. As an administrator you can give it to yourself. The change is recorded in the audit log.",
  },
} as const;

/** Shown in place of a page that needs an explicit grant. An administrator could already grant it under
 *  People; offering it here saves the one-person team a dead end. */
export function GrantGate({ grant, session }: { grant: keyof typeof GRANTS; session: SessionInfo }) {
  const qc = useQueryClient();
  const g = GRANTS[grant];
  const give = useMutation({
    mutationFn: () => api(`/api/people/${session.person!.id}`, { method: "PATCH", body: { [grant]: true } }),
    onSuccess: () => qc.invalidateQueries(),
  });
  if (!hasRole(session, "admin")) return <PermissionDenied what={g.what} />;
  return (
    <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
      <KeyRound size={22} aria-hidden="true" className="text-fg-muted" />
      <h2 className="text-base font-semibold text-fg">{g.title}</h2>
      <p className="text-sm text-fg-muted">{g.text}</p>
      <Button variant="primary" onClick={() => give.mutate()} loading={give.isPending}>
        Give me access
      </Button>
      {give.error && <Alert tone="danger">{give.error.message}</Alert>}
    </div>
  );
}
