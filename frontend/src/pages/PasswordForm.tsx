import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Button } from "../components/ui/Button";
import { Alert } from "../components/ui/Feedback";
import { Field, Input } from "../components/ui/Form";
import { useToast } from "../components/ui/Toast";
import { api, ApiError } from "../lib/api";
import { SESSION_KEY } from "../lib/session";

export function PasswordForm({ onDone }: { onDone?: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [mismatch, setMismatch] = useState(false);
  const qc = useQueryClient();
  const toast = useToast();
  const m = useMutation({
    mutationFn: () => api("/api/auth/password", { method: "POST", body: { current_password: current, new_password: next } }),
    onSuccess: async () => {
      setCurrent("");
      setNext("");
      setConfirm("");
      toast("Password changed. Other sessions were signed out.");
      await qc.invalidateQueries({ queryKey: SESSION_KEY });
      onDone?.();
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setMismatch(next !== confirm);
    if (next === confirm) m.mutate();
  };
  const err = m.error instanceof ApiError ? m.error : null;
  return (
    <form onSubmit={submit} className="flex max-w-sm flex-col gap-4">
      <Field label="Current password" error={err?.code === "current_password_incorrect" ? err.message : null}>
        <Input type="password" required value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" />
      </Field>
      <Field label="New password" hint="At least 12 characters." error={err?.code === "password_policy" ? err.message : null}>
        <Input type="password" required value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" />
      </Field>
      <Field label="Confirm new password" error={mismatch ? "The passwords don't match." : null}>
        <Input type="password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" />
      </Field>
      {err && !["current_password_incorrect", "password_policy"].includes(err.code) && <Alert tone="danger">{err.message}</Alert>}
      <div>
        <Button type="submit" variant="primary" loading={m.isPending}>
          Change password
        </Button>
      </div>
    </form>
  );
}
