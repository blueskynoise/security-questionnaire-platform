import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError } from "./api";

afterEach(() => {
  vi.restoreAllMocks();
  document.cookie = "sqp_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

function mockFetch(status: number, body: unknown) {
  return vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(status === 204 ? null : JSON.stringify(body), { status }));
}

describe("api client", () => {
  it("sends the client header and CSRF token on mutations", async () => {
    document.cookie = "sqp_csrf=tok123";
    const f = mockFetch(200, { ok: true });
    await api("/api/scopes", { method: "POST", body: { a: 1 }, idempotencyKey: "k1" });
    const headers = f.mock.calls[0]![1]!.headers as Record<string, string>;
    expect(headers["X-SQP-Client"]).toBe("web");
    expect(headers["X-CSRF-Token"]).toBe("tok123");
    expect(headers["Idempotency-Key"]).toBe("k1");
  });

  it("sends no CSRF or client header on GET", async () => {
    document.cookie = "sqp_csrf=tok123";
    const f = mockFetch(200, []);
    await api("/api/people");
    const headers = f.mock.calls[0]![1]!.headers as Record<string, string>;
    expect(headers["X-SQP-Client"]).toBeUndefined();
    expect(headers["X-CSRF-Token"]).toBeUndefined();
  });

  it("maps the error envelope to ApiError", async () => {
    mockFetch(409, { error: { code: "last_admin", message: "At least one admin must remain." } });
    await expect(api("/api/people/x", { method: "PATCH", body: {} })).rejects.toMatchObject({
      status: 409,
      code: "last_admin",
      message: "At least one admin must remain.",
    });
  });

  it("reports network failures without pretending success", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fetch failed"));
    const err = (await api("/api/health").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe("network_error");
  });

  it("returns undefined for 204", async () => {
    mockFetch(204, null);
    await expect(api("/api/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });
});
