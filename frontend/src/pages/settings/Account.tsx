import { Badge } from "../../components/ui/Badge";
import { SettingsSection } from "../../components/ui/Page";
import type { SessionInfo } from "../../lib/api";
import { ROLE_LABELS } from "../../lib/format";
import { PasswordForm } from "../PasswordForm";

export function AccountPage({ session }: { session: SessionInfo }) {
  const p = session.person!;
  return (
    <div>
      <SettingsSection id="profile-h" title="Profile" description="An administrator can change these.">
        <dl className="grid max-w-md grid-cols-[6rem_1fr] gap-y-3 text-sm">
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
      </SettingsSection>
      <SettingsSection id="pw-h" title="Change password" description="You stay signed in here and are signed out everywhere else.">
        <PasswordForm />
      </SettingsSection>
    </div>
  );
}
