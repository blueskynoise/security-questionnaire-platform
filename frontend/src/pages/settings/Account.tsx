import { Badge } from "../../components/ui/Badge";
import type { SessionInfo } from "../../lib/api";
import { ROLE_LABELS } from "../../lib/format";
import { PasswordForm } from "../PasswordForm";

export function AccountPage({ session }: { session: SessionInfo }) {
  const p = session.person!;
  return (
    <div className="flex flex-col gap-8">
      <section aria-labelledby="profile-h">
        <h2 id="profile-h" className="text-base font-semibold text-fg">Profile</h2>
        <dl className="mt-3 grid max-w-md grid-cols-[8rem_1fr] gap-y-2 text-sm">
          <dt className="text-fg-muted">Name</dt>
          <dd className="text-fg">{p.display_name}</dd>
          <dt className="text-fg-muted">Email</dt>
          <dd className="text-fg">{p.email}</dd>
          <dt className="text-fg-muted">Roles</dt>
          <dd className="flex flex-wrap gap-1">{p.roles.length ? p.roles.map((r) => <Badge key={r}>{ROLE_LABELS[r]}</Badge>) : <span className="text-fg-muted">No roles</span>}</dd>
          <dt className="text-fg-muted">Access</dt>
          <dd className="flex flex-wrap gap-1">
            {p.curation_access && <Badge>Historical curation</Badge>}
            {p.restricted_access && <Badge tone="warning">Restricted content</Badge>}
            {!p.curation_access && !p.restricted_access && <span className="text-fg-muted">Standard</span>}
          </dd>
        </dl>
      </section>
      <section aria-labelledby="pw-h">
        <h2 id="pw-h" className="mb-3 text-base font-semibold text-fg">Change password</h2>
        <PasswordForm />
      </section>
    </div>
  );
}
