import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../components/ui/Button";
import { Alert, ErrorState } from "../components/ui/Feedback";
import { Field, Input } from "../components/ui/Form";
import { api, ApiError, type SessionInfo } from "../lib/api";
import { useSetSession } from "../lib/session";
import { AuthLayout } from "./AuthLayout";

/** Collects only the workspace name and the first administrator (M1 acceptance). Nothing else is created. */
export function SetupPage({ session }: { session: SessionInfo }) {
  const [form, setForm] = useState({ workspace_name: "", admin_display_name: "", admin_email: "", admin_password: "", confirm: "" });
  const [localError, setLocalError] = useState<string | null>(null);
  const [token, setToken] = useState("");
  // A public deployment needs the server's one-time setup token (SQP_SETUP_TOKEN), so a visitor can't claim it.
  const status = useQuery({ queryKey: ["setup-status"], queryFn: () => api<{ setup_token_required?: boolean }>("/api/setup") });
  const tokenRequired = !!status.data?.setup_token_required;
  const setSession = useSetSession();
  const navigate = useNavigate();
  const m = useMutation({
    mutationFn: () => {
      const { confirm: _confirm, ...body } = form;
      return api<SessionInfo>("/api/setup", { method: "POST", body, headers: token ? { "X-SQP-Setup-Token": token.trim() } : undefined });
    },
    onSuccess: (s) => {
      setSession(s);
      navigate("/");
    },
  });
  const set = (k: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setLocalError(form.admin_password !== form.confirm ? "The passwords don't match." : null);
    if (form.admin_password === form.confirm) m.mutate();
  };
  const err = m.error instanceof ApiError ? m.error : null;
  const fieldErr = (name: string) =>
    err?.code === "validation_error" ? (err.details as { loc: string[]; msg: string }[] | undefined)?.find((d) => d.loc.includes(name))?.msg : undefined;

  return (
    <AuthLayout session={session} title="Set up your workspace" subtitle="This creates an empty workspace and its first administrator.">
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        {session.environment === "production" && (
          <Alert tone="warning" title="Not yet approved for real data">
            This build uses local sign-in for development and evaluation. Don't import real questionnaires until the production-readiness gate is met.
          </Alert>
        )}
        {tokenRequired && (
          <Field label="Setup token" hint="The value of SQP_SETUP_TOKEN set on the server. Only the person deploying the app has it." error={err?.code === "setup_token_invalid" || err?.code === "setup_token_not_configured" ? err.message : undefined}>
            <Input required type="password" value={token} onChange={(e) => setToken(e.target.value)} autoComplete="off" />
          </Field>
        )}
        <Field label="Workspace name" error={fieldErr("workspace_name")}>
          <Input required value={form.workspace_name} onChange={set("workspace_name")} autoComplete="organization" />
        </Field>
        <Field label="Your name" error={fieldErr("admin_display_name")}>
          <Input required value={form.admin_display_name} onChange={set("admin_display_name")} autoComplete="name" />
        </Field>
        <Field label="Your email" error={fieldErr("admin_email")}>
          <Input required type="email" value={form.admin_email} onChange={set("admin_email")} autoComplete="username" />
        </Field>
        <Field label="Password" hint="At least 12 characters. A passphrase works well." error={err?.code === "password_policy" ? err.message : fieldErr("admin_password")}>
          <Input required type="password" value={form.admin_password} onChange={set("admin_password")} autoComplete="new-password" />
        </Field>
        <Field label="Confirm password" error={localError}>
          <Input required type="password" value={form.confirm} onChange={set("confirm")} autoComplete="new-password" />
        </Field>
        {err && !["validation_error", "password_policy", "setup_token_invalid"].includes(err.code) && <ErrorState title="Setup failed" error={err} saved="nothing" />}
        <Button type="submit" variant="primary" loading={m.isPending} className="mt-1 w-full">
          Create workspace
        </Button>
      </form>
    </AuthLayout>
  );
}
