import { useMutation } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "../components/ui/Button";
import { Alert } from "../components/ui/Feedback";
import { Field, Input } from "../components/ui/Form";
import { api, ApiError, type SessionInfo } from "../lib/api";
import { useSetSession } from "../lib/session";
import { AuthLayout } from "./AuthLayout";

export function LoginPage({ session }: { session: SessionInfo }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const setSession = useSetSession();
  const navigate = useNavigate();
  const m = useMutation({
    mutationFn: () => api<SessionInfo>("/api/auth/login", { method: "POST", body: { email, password } }),
    onSuccess: (s) => {
      setSession(s);
      navigate("/");
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    m.mutate();
  };
  return (
    <AuthLayout title="Sign in" subtitle={session.workspace_name ?? undefined} demo={session.environment === "demo"}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <Field label="Email">
          <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" />
        </Field>
        <Field label="Password">
          <Input type="password" required value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
        </Field>
        {m.error && (
          <Alert tone="danger">{m.error instanceof ApiError ? m.error.message : "Sign-in failed. Try again."}</Alert>
        )}
        <Button type="submit" variant="primary" loading={m.isPending}>
          Sign in
        </Button>
      </form>
    </AuthLayout>
  );
}
