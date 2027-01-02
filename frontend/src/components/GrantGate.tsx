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

type Grant = keyof typeof GRANTS | "restricted_access";

/** An administrator gives themselves a permission no role includes. The server records it. */
function useGrant(grant: Grant, session: SessionInfo) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api(`/api/people/${session.person!.id}`, { method: "PATCH", body: { [grant]: true } }),
    onSuccess: () => qc.invalidateQueries(),
  });
}

/** Said where something can't be used because a past answer behind it is restricted, with the way out for
 *  someone who may open it. */
export function RestrictedNotice({ session, children }: { session: SessionInfo; children: string }) {
  const give = useGrant("restricted_access", session);
  const mine = hasRole(session, "admin") && !session.person?.restricted_access;
  return (
    <Alert
      tone="warning"
      title="This takes access to restricted content"
      action={
        mine && (
          <Button size="sm" onClick={() => give.mutate()} loading={give.isPending}>
            Give me access
          </Button>
        )
      }
    >
      {children} {mine ? "As an administrator you can give yourself access. It is recorded in the audit log." : "Someone who has it can decide this."}
      {give.error && <p className="mt-1 text-danger">{give.error.message}</p>}
    </Alert>
  );
}

/** Shown in place of a page that needs an explicit grant. An administrator could already grant it under
 *  People; offering it here saves the one-person team a dead end. */
export function GrantGate({ grant, session }: { grant: keyof typeof GRANTS; session: SessionInfo }) {
  const g = GRANTS[grant];
  const give = useGrant(grant, session);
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
