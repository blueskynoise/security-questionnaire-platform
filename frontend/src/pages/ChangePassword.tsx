import type { SessionInfo } from "../lib/api";
import { AuthLayout } from "./AuthLayout";
import { PasswordForm } from "./PasswordForm";

export function ChangePasswordPage({ session }: { session: SessionInfo }) {
  return (
    <AuthLayout title="Choose a new password" subtitle="Your administrator set a temporary password. Replace it to continue." demo={session.environment === "demo"}>
      <PasswordForm />
    </AuthLayout>
  );
}
