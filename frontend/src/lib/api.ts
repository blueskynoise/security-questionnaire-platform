// Thin API client. Mutations send the SPA client header and echo the CSRF cookie (02 §8).

import type { BrandingView } from "./branding";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

function readCookie(name: string): string | undefined {
  return document.cookie
    .split("; ")
    .find((c) => c.startsWith(`${name}=`))
    ?.slice(name.length + 1);
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export async function api<T>(
  path: string,
  init: {
    method?: string;
    body?: unknown;
    /** A file sent as it is. */
    raw?: Blob;
    idempotencyKey?: string;
    signal?: AbortSignal;
    headers?: Record<string, string>;
  } = {},
): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    headers["X-SQP-Client"] = "web";
    const csrf = readCookie("sqp_csrf");
    if (csrf) headers["X-CSRF-Token"] = decodeURIComponent(csrf);
  }
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (init.idempotencyKey) headers["Idempotency-Key"] = init.idempotencyKey;
  if (init.headers) Object.assign(headers, init.headers);

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: init.raw ?? (init.body === undefined ? undefined : JSON.stringify(init.body)),
      signal: init.signal,
    });
  } catch {
    throw new ApiError(0, "network_error", "Couldn't reach the server. Check your connection and retry.");
  }
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const err = data?.error;
    throw new ApiError(res.status, err?.code ?? "unknown_error", err?.message ?? `Request failed (${res.status}).`, err?.details);
  }
  return data as T;
}

export type Role = "admin" | "compliance" | "approver" | "sme" | "viewer";

export interface Person {
  id: string;
  display_name: string;
  email: string | null;
  slack_user_id: string | null;
  login_enabled: boolean;
  roles: Role[];
  restricted_access: boolean;
  /** Explicit grant: historical sources and unverified candidates. No role implies it. */
  curation_access: boolean;
  /** Explicit grant: administer external AI processing policy (D27). No role implies it. */
  processing_access: boolean;
  status: "active" | "deactivated";
  created_at: string;
}

export interface SessionInfo {
  authenticated: boolean;
  environment: "production" | "demo";
  setup_required: boolean;
  workspace_name: string | null;
  person: Person | null;
  csrf_token: string | null;
  must_change_password: boolean;
  readiness_notice: string | null;
  branding: BrandingView;
}

export type ScopeKind = "product" | "team" | "business_unit" | "service" | "other";

export interface Scope {
  id: string;
  kind: ScopeKind;
  name: string;
  parent_id: string | null;
  status: "active" | "archived";
  created_at: string;
}

export interface WorkspaceSettingsResponse {
  name: string;
  environment: string;
  settings: Record<string, unknown> & {
    on_demand_freshness_days: number;
    maintained_freshness_days: number;
    recurrence_min_occurrences: number;
    recurrence_min_questionnaires: number;
    sme_interpretation_review_required: boolean;
    retention: Record<string, number | boolean | null>;
    approvals: { require_separate_approvers: boolean; require_separate_approvers_for_disclosure: string[] };
  };
}

export interface AuditEvent {
  id: string;
  type: string;
  category: string;
  occurred_at: string;
  actor_type: string;
  actor_id: string | null;
  subject_type: string;
  subject_id: string;
  payload: Record<string, unknown>;
}

export const peopleQuery = { queryKey: ["people"], queryFn: () => api<Person[]>("/api/people") };
