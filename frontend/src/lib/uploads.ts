// Uploads outlive the page that started them: the operator can look around while files are sent.
import { useSyncExternalStore } from "react";

export interface Upload {
  id: number;
  name: string;
  size: number;
  sent: number;
  state: "waiting" | "sending" | "done" | "refused";
  error?: string;
}

interface Job extends Upload {
  file: File;
  customer: string | null;
}

const AT_ONCE = 3;
const NONE: readonly Upload[] = [];
const jobs = new Map<string, Job[]>();
const listeners = new Set<() => void>();
let next = 1;

function changed(importId: string) {
  jobs.set(importId, [...(jobs.get(importId) ?? [])]); // a new array, so readers notice
  listeners.forEach((l) => l());
}

const active = () => [...jobs.values()].some((js) => js.some((j) => j.state === "waiting" || j.state === "sending"));

function warnBeforeLeaving(e: BeforeUnloadEvent) {
  e.preventDefault();
}

export function startUploads(importId: string, files: File[], customer: string | null = null) {
  const added = files.map((file): Job => ({ id: next++, file, name: file.name, size: file.size, sent: 0, state: "waiting", customer }));
  jobs.set(importId, [...(jobs.get(importId) ?? []), ...added]);
  window.addEventListener("beforeunload", warnBeforeLeaving);
  changed(importId);
  pump(importId);
}

export function retryUpload(importId: string, id: number) {
  const j = jobs.get(importId)?.find((x) => x.id === id);
  if (!j || j.state !== "refused") return;
  Object.assign(j, { state: "waiting", sent: 0, error: undefined });
  window.addEventListener("beforeunload", warnBeforeLeaving);
  changed(importId);
  pump(importId);
}

function pump(importId: string) {
  const list = jobs.get(importId) ?? [];
  let free = AT_ONCE - list.filter((j) => j.state === "sending").length;
  for (const j of list) {
    if (free <= 0) break;
    if (j.state !== "waiting") continue;
    free--;
    send(importId, j);
  }
  if (!active()) window.removeEventListener("beforeunload", warnBeforeLeaving);
}

/** One file as the raw request body. XMLHttpRequest, because fetch does not report upload progress. */
function send(importId: string, j: Job) {
  j.state = "sending";
  const query = new URLSearchParams({ filename: j.name, ...(j.customer ? { customer_name: j.customer } : {}) });
  const x = new XMLHttpRequest();
  x.open("POST", `/api/history/batches/${importId}/files?${query}`);
  x.setRequestHeader("X-SQP-Client", "web");
  x.setRequestHeader("Content-Type", "application/octet-stream");
  const csrf = document.cookie.split("; ").find((c) => c.startsWith("sqp_csrf="))?.slice("sqp_csrf=".length);
  if (csrf) x.setRequestHeader("X-CSRF-Token", decodeURIComponent(csrf));
  x.upload.onprogress = (e) => {
    j.sent = e.loaded;
    changed(importId);
  };
  const finish = (error?: string) => {
    j.state = error ? "refused" : "done";
    j.error = error;
    j.sent = error ? 0 : j.size;
    changed(importId);
    pump(importId);
  };
  x.onload = () => {
    if (x.status < 300) return finish();
    let message: string | undefined;
    try {
      message = (JSON.parse(x.responseText) as { error?: { message?: string } }).error?.message;
    } catch {
      /* not JSON: a proxy's own error page */
    }
    finish(message ?? `The server refused it (${x.status}).`);
  };
  x.onerror = () => finish("The connection was lost. Nothing was stored for this file.");
  x.send(j.file);
}

export function useUploads(importId: string): readonly Upload[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => jobs.get(importId) ?? NONE,
  );
}
