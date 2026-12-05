import { useQueryClient } from "@tanstack/react-query";
import { Button } from "../components/ui/Button";
import { api, type SessionInfo } from "../lib/api";
import { SESSION_KEY } from "../lib/session";
import { AuthLayout } from "./AuthLayout";
import { PasswordForm } from "./PasswordForm";

export function ChangePasswordPage({ session }: { session: SessionInfo }) {
  const qc = useQueryClient();
  async function signOut() {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } finally {
      await qc.invalidateQueries({ queryKey: SESSION_KEY });
    }
  }
  return (
    <AuthLayout title="Choose a new password" subtitle="Your administrator set a temporary password. Replace it to continue." demo={session.environment === "demo"}>
      <PasswordForm />
      <div className="mt-4 border-t border-border pt-3 text-right">
        <Button variant="ghost" size="sm" onClick={() => void signOut()}>
          Sign out
        </Button>
      </div>
    </AuthLayout>
  );
}
