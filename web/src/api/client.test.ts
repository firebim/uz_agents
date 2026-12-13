import { afterEach, describe, expect, it, vi } from "vitest";
import { errorKey } from "../app/flows";
import { API } from "../test/fixtures";
import { err, fakeServer, ok } from "../test/harness";
import { ApiError, createApiClient, type SlowState } from "./client";

afterEach(() => {
  vi.useRealTimers();
});

describe("api client", () => {
  it("REQ-040-3 Authorization from the wrapper on authed calls only; ids only URL-encoded in the path", async () => {
    const server = fakeServer({
      "GET /config": ok({}),
      "GET /me": ok({}),
      "GET /notices/demo%3Ax": ok({}),
      "PUT /me/notices/govuz%3A1/self-report": ok({}),
      "POST /me/notices/govuz%3A1/calendar/send": ok({ sent: true }),
      "GET /opportunities?include_closed=true": ok([]),
    });
    const api = createApiClient({ baseUrl: `${API}/`, authHeader: () => "tma signed", fetch: server.fetch });
    await api.getConfig();
    await api.getMe();
    await api.getNotice("demo:x");
    await api.putSelfReport("govuz:1", "yes");
    await api.sendCalendar("govuz:1");
    await api.getOpportunities(true);
    expect(server.calls[0]!.headers).toEqual({ Accept: "application/json" });
    for (const c of server.calls.slice(1)) {
      expect(c.headers.Authorization).toBe("tma signed");
      expect(c.headers["X-Admin-Token"]).toBeUndefined();
    }
    expect(server.calls[3]!.body).toEqual({ on_list: "yes" });
    expect(server.calls[3]!.headers["Content-Type"]).toBe("application/json");
  });

  it("REQ-040-25 X-Admin-Token is never sent, and no wrapper means no authed call", async () => {
    const server = fakeServer({ "GET /me": ok({}) });
    const api = createApiClient({ baseUrl: API, authHeader: null, fetch: server.fetch });
    await expect(api.getMe()).rejects.toMatchObject({ status: 401, code: "auth_missing" });
    expect(server.calls).toHaveLength(0);
  });

  it("040 §3.1 ErrorResponse → ApiError; message_key shown only if it is a UI key", async () => {
    const server = fakeServer({
      "GET /me": err(409, "profile_required", "error.invalid_input"),
      "GET /me/notify": err(500, "x", "admin.secret"),
    });
    const api = createApiClient({ baseUrl: API, authHeader: () => "tma a", fetch: server.fetch });
    const e1 = await api.getMe().catch((e: unknown) => e);
    expect(e1).toBeInstanceOf(ApiError);
    expect(e1).toMatchObject({ status: 409, code: "profile_required" });
    expect(errorKey(e1)).toBe("error.invalid_input");
    expect(errorKey(await api.getNotify().catch((e: unknown) => e))).toBe("error.generic");
    const broken = createApiClient({
      baseUrl: API,
      authHeader: () => "tma a",
      fetch: async () => new Response("<html>", { status: 502 }),
    });
    await expect(broken.getMe()).rejects.toMatchObject({ status: 502, code: "http_502" });
    const offline = createApiClient({ baseUrl: API, authHeader: () => "tma a", fetch: async () => Promise.reject(new TypeError("x")) });
    await expect(offline.getMe()).rejects.toMatchObject({ status: 0, code: "network" });
  });

  it("REQ-040-23 10 s → common.waking, 90 s → common.retry (request aborted), reset clears", async () => {
    vi.useFakeTimers();
    const states: SlowState[] = [];
    let signal: AbortSignal | undefined;
    const api = createApiClient({
      baseUrl: API,
      authHeader: () => "tma a",
      onSlowChange: (s) => states.push(s),
      fetch: (_input, init) =>
        new Promise((_resolve, reject) => {
          signal = init?.signal ?? undefined;
          signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
        }),
    });
    const pending = api.getMe().catch((e: unknown) => e);
    await vi.advanceTimersByTimeAsync(9_999);
    expect(states).toEqual([]);
    await vi.advanceTimersByTimeAsync(1);
    expect(states).toEqual(["waking"]);
    await vi.advanceTimersByTimeAsync(80_000);
    expect(states).toEqual(["waking", "retry"]);
    expect(signal?.aborted).toBe(true);
    expect(await pending).toMatchObject({ status: 0, code: "timeout" });
    api.resetSlow();
    expect(states.at(-1)).toBe("ok");
  });

  it("REQ-040-23 a fast answer never shows waking", async () => {
    vi.useFakeTimers();
    const states: SlowState[] = [];
    const server = fakeServer({ "GET /config": ok({ today: "2026-10-08" }) });
    const api = createApiClient({ baseUrl: API, authHeader: null, fetch: server.fetch, onSlowChange: (s) => states.push(s) });
    await api.getConfig();
    await vi.advanceTimersByTimeAsync(100_000);
    expect(states).toEqual([]);
  });
});
