/**
 * Admin mini app (050 REQ-050-5·6·15~17, AC-050-4) against a fake API server and a fake
 * Telegram WebApp. Preset timing runs on virtual timers; no real network, no `Date`.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { isAdminPath, resolveRoute } from "../../App";
import { createI18n } from "../../i18n";
import ko from "../../i18n/ko.json";
import { API } from "../../test/fixtures";
import {
  allByTestId,
  byTestId,
  click,
  err,
  fakeServer,
  fakeWebApp,
  mount,
  ok,
  type Handler,
  type Mounted,
} from "../../test/harness";
import type {
  AgentMetricsResponse,
  AgentRunSummary,
  DashboardResponse,
  JobRunView,
  NoticeStat,
  NoticeTrace,
  VersionTrace,
} from "../../types/contracts";
import { AdminApp } from "./AdminApp";
import { createAdminApi } from "./adminApi";
import { highlight } from "./highlight";
import { POLL_MS, PRESETS, runPreset, TIMEOUT_MS, type PresetResult, type Timers } from "./presets";

// ---- virtual timers ----

class VirtualTimers implements Timers {
  now = 0;
  private seq = 0;
  private queue: { id: number; at: number; fn: () => void }[] = [];

  set(fn: () => void, ms: number): unknown {
    const id = ++this.seq;
    this.queue.push({ id, at: this.now + ms, fn });
    return id;
  }

  clear(handle: unknown): void {
    this.queue = this.queue.filter((t) => t.id !== handle);
  }

  /** Fire timers in time order (letting promises settle between) until `done()`. */
  async runUntil(done: () => boolean, maxSteps = 1_000): Promise<void> {
    for (let i = 0; i < maxSteps; i++) {
      for (let r = 0; r < 2; r++) await new Promise((res) => setTimeout(res, 0));
      if (done()) return;
      this.queue.sort((a, b) => a.at - b.at || a.id - b.id);
      const next = this.queue.shift();
      if (!next) continue;
      this.now = next.at;
      next.fn();
    }
    throw new Error("runUntil: did not finish");
  }
}

// ---- fixtures ----

const ADMIN = createI18n("ko").t("admin.forbidden");
const preset = (name: string) => PRESETS.find((p) => p.name === name)!;

function run(runId: string, status: JobRunView["display_status"], path = "229236"): JobRunView {
  return {
    run_id: runId,
    job: "pipeline",
    trigger: "api",
    request: { mode: "snapshot", path, llm: "recorded" },
    business_date: "2026-10-08",
    clock_source: "admin",
    started_at: "2027-07-04T03:00:00Z",
    finished_at: status === "running" ? null : "2027-07-04T03:00:01Z",
    status: status === "abandoned" ? "running" : status,
    error_code: status === "failed" ? "PipelineNoticeError" : null,
    notices: [],
    issues: [],
    notify_report: null,
    display_status: status,
  };
}

const demoRow: NoticeStat = {
  id: "demo:welding-2027",
  title: "WELDING TRAINING SELECTION FOR CANDIDATES IN THE SPAS DATABASE (FICTIONAL NOTICE)",
  source_kind: "demo_fixture",
  source_url: "https://gov.uz/en/migration/news",
  snapshot_at: null,
  state: "active_with_held",
  current_version: 2,
  latest_version: 3,
  latest_reason_codes: ["quote_not_found"],
  published_on: "2027-07-04",
  open_on: "2027-07-04",
  deadline: "2027-07-20",
  phase: "open",
  days_left: 10,
  counts: { eligible: 2, needs_check: 0, not_eligible: 1 },
  reach: { targets: 2, reached: 2, unknown: 0, in_progress: 0, blocked: 0, failed: 0, not_sent: 0, not_sent_no_dm: 0 },
  first_sent_on: "2027-07-04",
  lag_days: 0,
};

const realRow: NoticeStat = {
  ...demoRow,
  id: "govuz:229236",
  title: "LONG-AWAITED SELECTION",
  source_kind: "snapshot",
  source_url: "https://gov.uz/en/migration/news/view/229236",
  snapshot_at: "2026-12-13T07:44:53Z",
  state: "active",
  current_version: 1,
  latest_version: 1,
  latest_reason_codes: null,
};

function dashboard(runs: JobRunView[] = [], notices: NoticeStat[] = [demoRow, realRow]): DashboardResponse {
  return {
    config: { today: "2027-07-10", clock_source: "admin", demo_mode: true, languages: ["uz", "ru", "ko", "en"] },
    notifier_mode: "dm",
    users: { profiles: 3, dm_allowed: 3, selected: 0 },
    notices,
    runs,
  };
}

const BODY =
  "Who can participate?\n\nDocument submission — July 4–20\n\nDocuments are accepted at the territorial branches";

function version(n: number, over: Partial<VersionTrace> = {}): VersionTrace {
  return {
    version: n,
    is_current: n === 2,
    kind: "opportunity",
    verification: "passed",
    reason_codes: [],
    snapshot: {
      fetched_at: "2026-12-14T11:55:43Z",
      content_hash: "abcdef0123456789",
      html_title: demoRow.title,
      published_on: "2027-07-04",
      body_text: BODY,
    },
    run: {
      run_id: "r",
      model: "recorded",
      prompt_version: "p1",
      duration_ms: 0,
      extraction_source: "recorded",
      created_at: "2027-07-04T03:00:00Z",
    },
    extraction: null,
    checks: [
      { target: "window", quote: "Document submission — July 4–20", result: "passed", code: null },
      { target: "submit_where", quote: "documents are accepted", result: "passed", code: null },
      { target: "deadline_may_change", quote: null, result: "absent", code: null },
    ],
    rules_input: null,
    events: [],
    ...over,
  };
}

const trace: NoticeTrace = {
  notice: {
    id: "demo:welding-2027",
    source_kind: "demo_fixture",
    source_url: "https://gov.uz/en/migration/news",
    snapshot_at: null,
    current_version: 2,
    latest_version: 3,
  },
  versions: [
    version(3, {
      is_current: false,
      verification: "held",
      reason_codes: ["quote_not_found"],
      checks: [{ target: "window", quote: "Document submission — July 4–31", result: "failed", code: "quote_not_found" }],
    }),
    version(2),
  ],
  eligibility: {
    version: 2,
    counts: { eligible: 2, needs_check: 0, not_eligible: 1 },
    conditions: [
      {
        condition_id: "c1",
        type: "validity_after",
        group: 1,
        evidence_quote: "Those whose documents…",
        inferred: false,
        pass_count: 2,
        fail_count: 1,
        unknown_count: 0,
        codes: { validity_too_short: 1 },
      },
    ],
  },
};

// ---- helpers ----

let mounted: Mounted | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.restoreAllMocks();
});

function setup(routes: Record<string, Handler | Handler[]>) {
  const server = fakeServer(routes);
  const tg = fakeWebApp({ languageCode: "ko" });
  const api = createAdminApi({ baseUrl: API, authHeader: () => tg.port.authHeader(), fetch: server.fetch });
  return { server, tg, api };
}

async function renderAdmin(routes: Record<string, Handler | Handler[]>, timers?: Timers) {
  const ctx = setup(routes);
  mounted = await mount(<AdminApp port={ctx.tg.port} api={ctx.api} i18n={createI18n("ko")} timers={timers} />);
  return { ...ctx, container: mounted.container };
}

async function drive(promise: Promise<PresetResult>, timers: VirtualTimers): Promise<PresetResult> {
  let result: PresetResult | undefined;
  void promise.then((r) => (result = r));
  await timers.runUntil(() => result !== undefined);
  return result!;
}

// ---- REQ-050-16 ----

describe("presets (050 §3.4, REQ-050-16)", () => {
  it("REQ-050-16 preset stops on failure", async () => {
    const timers = new VirtualTimers();
    const { server, api } = setup({
      "PUT /admin/clock": ok(dashboard().config),
      "POST /admin/jobs/pipeline": [ok({ job: "pipeline", run_id: "r1" }), ok({ job: "pipeline", run_id: "r2" })],
      "GET /admin/dashboard": [ok(dashboard([run("r1", "running")])), ok(dashboard([run("r1", "failed")]))],
    });
    const result = await drive(runPreset(api, preset("replay_2026"), { timers }), timers);
    expect(result).toEqual({ ok: false, code: "failed", runIds: ["r1"] });
    expect(server.count("POST /admin/jobs/pipeline")).toBe(1); // the second job is never sent
    expect(server.count("GET /admin/dashboard")).toBe(2);
    expect(timers.now).toBe(2 * POLL_MS); // read every 3 s
    expect(server.calls[0]).toMatchObject({ method: "PUT", path: "/admin/clock", body: { date: "2026-10-08" } });
  });

  it("REQ-050-16 preset stops on a non-2xx answer and on abandoned", async () => {
    const timers = new VirtualTimers();
    const busy = setup({
      "PUT /admin/clock": ok(dashboard().config),
      "POST /admin/jobs/pipeline": err(409, "job_running"),
    });
    expect(await drive(runPreset(busy.api, preset("demo_open"), { timers }), timers)).toEqual({
      ok: false,
      code: "job_running",
      runIds: [],
    });
    expect(busy.server.count("GET /admin/dashboard")).toBe(0);

    const dead = setup({
      "PUT /admin/clock": ok(dashboard().config),
      "POST /admin/jobs/remind": ok({ job: "remind", run_id: "r9" }),
      "GET /admin/dashboard": ok(dashboard([run("r9", "abandoned")])),
    });
    const result = await drive(runPreset(dead.api, preset("demo_d7"), { timers }), timers);
    expect(result).toMatchObject({ ok: false, code: "abandoned" });
    expect(dead.server.calls[1]).toMatchObject({ method: "POST", path: "/admin/jobs/remind", body: undefined });
  });

  it("REQ-050-16 preset stops after 5 minutes of running", async () => {
    const timers = new VirtualTimers();
    const { server, api } = setup({
      "PUT /admin/clock": ok(dashboard().config),
      "POST /admin/jobs/pipeline": ok({ job: "pipeline", run_id: "r1" }),
      "GET /admin/dashboard": ok(dashboard([run("r1", "running")])),
    });
    const result = await drive(runPreset(api, preset("demo_change"), { timers }), timers);
    expect(result).toMatchObject({ ok: false, code: "timeout" });
    expect(timers.now).toBe(TIMEOUT_MS);
    expect(server.count("GET /admin/dashboard")).toBe(TIMEOUT_MS / POLL_MS - 1);
  }, 30_000);

  it("REQ-050-16 runs jobs in order and clock presets only set the clock", async () => {
    const timers = new VirtualTimers();
    const { server, api } = setup({
      "PUT /admin/clock": ok(dashboard().config),
      "POST /admin/jobs/pipeline": [ok({ job: "pipeline", run_id: "r1" }), ok({ job: "pipeline", run_id: "r2" })],
      "GET /admin/dashboard": [
        ok(dashboard([])), // row not written yet: keep waiting
        ok(dashboard([run("r1", "succeeded")])),
        ok(dashboard([run("r2", "succeeded", "231352"), run("r1", "succeeded")])),
      ],
    });
    const result = await drive(runPreset(api, preset("replay_2026"), { timers }), timers);
    expect(result).toEqual({ ok: true, runIds: ["r1", "r2"] });
    const sequence = server.calls.map((c) => `${c.method} ${c.path}`);
    expect(sequence).toEqual([
      "PUT /admin/clock",
      "POST /admin/jobs/pipeline",
      "GET /admin/dashboard",
      "GET /admin/dashboard",
      "POST /admin/jobs/pipeline",
      "GET /admin/dashboard",
    ]);
    expect(server.calls[1]!.body).toEqual({ mode: "snapshot", path: "229236", llm: "recorded" });
    expect(server.calls[4]!.body).toEqual({ mode: "snapshot", path: "231352", llm: "recorded" });

    for (const [name, date] of [
      ["clock_demo", "2027-07-04"],
      ["clock_system", null],
    ] as const) {
      const only = setup({ "PUT /admin/clock": ok(dashboard().config) });
      expect(await drive(runPreset(only.api, preset(name), { timers }), timers)).toEqual({ ok: true, runIds: [] });
      expect(only.server.calls.map((c) => [c.method, c.path, c.body])).toEqual([["PUT", "/admin/clock", { date }]]);
    }
  });

  it("050 §3.4 preset table: seven presets, every pipeline is recorded", () => {
    expect(PRESETS.map((p) => p.name)).toEqual([
      "replay_2026",
      "demo_open",
      "demo_d7",
      "demo_change",
      "demo_fabricated",
      "clock_demo",
      "clock_system",
    ]);
    for (const p of PRESETS) for (const j of p.jobs) if (j.job === "pipeline") expect(j.body?.llm).toBe("recorded");
    expect(preset("demo_fabricated").jobs[0]!.body?.path).toBe("welding-2027-v3-fabricated");
  });
});

// ---- screens ----

describe("admin screens", () => {
  it("AC-050-4 admin forbidden", async () => {
    const { container, server } = await renderAdmin({ "GET /admin/dashboard": err(403, "admin_forbidden") });
    expect(byTestId(container, "admin-forbidden")!.textContent).toBe(ADMIN);
    expect(container.textContent).toBe(ADMIN); // nothing else is shown
    expect(server.count("GET /admin/dashboard")).toBe(1);
  });

  it("AC-050-4 admin forbidden on the trace screen too", async () => {
    const { container } = await renderAdmin({
      "GET /admin/dashboard": ok(dashboard()),
      "GET /admin/notices/demo%3Awelding-2027/trace": err(403, "admin_forbidden"),
    });
    await click(allByTestId(container, "open-trace")[0]!);
    expect(container.textContent).toBe(ADMIN);
  });

  it("REQ-050-15 initData only: no X-Admin-Token, no web storage", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const { server, container } = await renderAdmin({
      "GET /admin/dashboard": ok(dashboard()),
      "PUT /admin/clock": ok(dashboard().config),
    });
    await click(byTestId(container, "preset-clock_demo"));
    expect(server.calls.length).toBeGreaterThan(1);
    for (const call of server.calls) {
      expect(call.headers.Authorization).toMatch(/^tma /);
      for (const name of Object.keys(call.headers)) expect(["Accept", "Authorization", "Content-Type"]).toContain(name);
    }
    expect(setItem).not.toHaveBeenCalled();
  });

  it("REQ-050-17 notice rows carry the source label and the original link; demo banner on top", async () => {
    const { container, tg } = await renderAdmin({ "GET /admin/dashboard": ok(dashboard()) });
    const rows = allByTestId(container, "notice-row");
    expect(rows.map((r) => r.dataset.id)).toEqual(["demo:welding-2027", "govuz:229236"]);
    expect(byTestId(rows[0]!, "source-label")!.textContent).toBe("[DEMO]");
    expect(byTestId(rows[1]!, "source-label")!.textContent).toBe("[CACHED] 2026-12-13 12:44");
    expect(byTestId(rows[0]!, "state")!.textContent).toBe("active_with_held"); // contract value as-is
    expect(byTestId(rows[0]!, "latest-reason-codes")!.textContent).toBe("quote_not_found");
    expect(byTestId(rows[0]!, "counts")!.textContent).toContain("eligible=2");
    await click(rows[1]!.querySelector("button.underline"));
    expect(tg.record.openLink).toEqual(["https://gov.uz/en/migration/news/view/229236"]);
    expect(byTestId(container, "clock-banner")!.textContent).toContain("2027-07-10");
  });

  it("050 §3.4 reset needs the confirm panel", async () => {
    const { container, server } = await renderAdmin({
      "GET /admin/dashboard": ok(dashboard()),
      "POST /admin/demo/reset": ok({ notices_deleted: 1, users_reset: 3, rows_deleted: { notices: 1 } }),
    });
    await click(byTestId(container, "reset"));
    expect(byTestId(container, "confirm-reset")!.textContent).toContain(ko.admin.confirm_reset);
    await click(byTestId(container, "confirm-reset-no"));
    expect(server.count("POST /admin/demo/reset")).toBe(0);
    await click(byTestId(container, "reset"));
    await click(byTestId(container, "confirm-reset-yes"));
    expect(server.count("POST /admin/demo/reset")).toBe(1);
    expect(byTestId(container, "reset-result")!.textContent).toContain("notices_deleted=1");
    expect(server.count("GET /admin/dashboard")).toBe(2); // reloaded after the reset
  });

  it("REQ-050-16 a failed preset shows its code on the dashboard", async () => {
    const timers = new VirtualTimers();
    const { container, server } = await renderAdmin(
      {
        "GET /admin/dashboard": [ok(dashboard()), ok(dashboard([run("r1", "failed")]))],
        "PUT /admin/clock": ok(dashboard().config),
        "POST /admin/jobs/pipeline": ok({ job: "pipeline", run_id: "r1" }),
      },
      timers,
    );
    await click(byTestId(container, "preset-replay_2026"));
    await timers.runUntil(() => byTestId(container, "admin-error") !== null);
    expect(byTestId(container, "admin-error")!.textContent).toContain("failed");
    expect(server.count("POST /admin/jobs/pipeline")).toBe(1);
  });

  it("AC-050-4 admin forbidden from a preset or the reset stops every admin call", async () => {
    const preset403 = await renderAdmin({
      "GET /admin/dashboard": ok(dashboard()),
      "PUT /admin/clock": err(403, "admin_forbidden"),
    });
    await click(byTestId(preset403.container, "preset-clock_demo"));
    expect(preset403.container.textContent).toBe(ADMIN);
    expect(preset403.server.count("GET /admin/dashboard")).toBe(1); // no reload after 403
    mounted?.unmount();

    const reset403 = await renderAdmin({
      "GET /admin/dashboard": ok(dashboard()),
      "POST /admin/demo/reset": err(403, "admin_forbidden"),
    });
    await click(byTestId(reset403.container, "reset"));
    await click(byTestId(reset403.container, "confirm-reset-yes"));
    expect(reset403.container.textContent).toBe(ADMIN);
    expect(reset403.server.count("GET /admin/dashboard")).toBe(1);
  });

  it("REQ-050-16 trace links are disabled while a preset polls", async () => {
    const timers = new VirtualTimers();
    const { container } = await renderAdmin(
      {
        "GET /admin/dashboard": [
          ok(dashboard()),
          ok(dashboard([run("r1", "running")])),
          ok(dashboard([run("r1", "succeeded")])),
        ],
        "PUT /admin/clock": ok(dashboard().config),
        "POST /admin/jobs/pipeline": ok({ job: "pipeline", run_id: "r1" }),
      },
      timers,
    );
    const traceLinks = () => allByTestId(container, "open-trace") as HTMLButtonElement[];
    await click(byTestId(container, "preset-demo_open"));
    await timers.runUntil(() => byTestId(container, "preset-running") !== null);
    expect(traceLinks().every((b) => b.disabled)).toBe(true);
    await timers.runUntil(() => byTestId(container, "preset-running") === null);
    expect(traceLinks().every((b) => !b.disabled)).toBe(true);
  });

  it("REQ-050-5 REQ-050-6 trace shows the stored record with case-sensitive highlights", async () => {
    const { container, tg } = await renderAdmin({
      "GET /admin/dashboard": ok(dashboard()),
      "GET /admin/notices/demo%3Awelding-2027/trace": ok(trace),
    });
    await click(allByTestId(container, "open-trace")[0]!);
    expect(tg.record.backVisible).toBe(true);
    const versions = allByTestId(container, "version");
    expect(versions.map((v) => v.dataset.version)).toEqual(["3", "2"]);
    expect(byTestId(versions[0]!, "extraction-source")!.textContent).toBe("recorded");
    const failed = versions[0]!.querySelector('[data-testid="check"][data-target="window"]') as HTMLElement;
    expect(failed.dataset.result).toBe("failed");
    expect(failed.textContent).toContain("quote_not_found");
    expect(allByTestId(versions[0]!, "hl")).toEqual([]); // a failed quote is never highlighted

    const marks = allByTestId(versions[1]!, "hl").map((m) => m.textContent);
    expect(marks).toEqual(["Document submission — July 4–20"]); // "documents are accepted" ≠ "Documents…"
    expect(byTestId(versions[1]!, "body")!.textContent).toBe(BODY);
    const summary = byTestId(container, "eligibility-summary")!;
    expect(summary.textContent).toContain("eligible=2");
    expect(summary.textContent).toContain("validity_too_short:1");
    await click(byTestId(container, "back"));
    expect(allByTestId(container, "notice-row")).toHaveLength(2);
  });
});

// ---- agent metrics ----

const METRICS = "GET /admin/agent/metrics?window_hours=24";
const TRACES = "GET /admin/agent/traces?limit=20";

const metrics: AgentMetricsResponse = {
  window_hours: 24,
  turns: 42,
  p50_ms: 1200,
  p95_ms: 8400,
  guard_triggered_rate: 0.125,
  offline_fallback_rate: 0.05,
  tokens_per_successful_task: 7533.4,
  playground_budget: { business_date: "2027-07-04", live_count: 12, daily_limit: 300, used_ratio: 0.04 },
  db_size_bytes: 100 * 1024 * 1024,
  storage_warning: false,
  drift_warnings: [],
};

const agentRun: AgentRunSummary = {
  trace_id: "a".repeat(32),
  started_at: "2027-07-04T03:00:00Z",
  mode: "demo",
  channel: "telegram",
  business_date: "2027-07-04",
  lang: "uz",
  model: "m",
  prompt_version: "chat-v1+guard-v1",
  status: "ok",
  answer_type: "compare",
  guard_flags: ["pii_phone"],
  error_code: null,
  total_ms: 900,
  usage: { input_tokens: 100, output_tokens: 20 },
};

describe("REQ-060-18 agent metrics panel", () => {
  const withDashboard = (routes: Record<string, Handler | Handler[]>) =>
    renderAdmin({ "GET /admin/dashboard": ok(dashboard()), ...routes });
  const metric = (root: HTMLElement, name: string) => root.querySelector(`[data-metric="${name}"]`)!.textContent;

  it("REQ-060-18 shows the metrics of 24 h and the newest traces", async () => {
    const failed: AgentRunSummary = {
      ...agentRun,
      trace_id: "b".repeat(32),
      status: "error",
      answer_type: null,
      guard_flags: [],
      error_code: "https://evil.example",
      total_ms: null,
      usage: {},
    };
    const { container, server } = await withDashboard({ [METRICS]: ok(metrics), [TRACES]: ok([failed, agentRun]) });
    expect(metric(container, "turns")).toBe("42");
    expect(metric(container, "offline_fallback_rate")).toBe("5.0%");
    expect(metric(container, "guard_triggered_rate")).toBe("12.5%");
    expect(metric(container, "p50 · p95")).toBe("1200 ms · 8400 ms");
    expect(metric(container, "tokens_per_successful_task")).toBe("7533");
    expect(metric(container, "playground_budget")).toBe("12 / 300");
    expect(metric(container, "db_size")).toBe("100.0 MB");
    expect(allByTestId(container, "agent-warning")).toEqual([]);

    const rows = allByTestId(container, "agent-trace-row");
    expect(rows.map((r) => r.dataset.status)).toEqual(["error", "ok"]);
    expect(rows[1]!.textContent).toBe(
      "2027-07-04 08:00 ok demo/telegram · uz · compare · 900 ms · 120 tok · pii_phone",
    );
    // REQ-060-19: text only, addresses defanged.
    expect(rows[0]!.textContent).toContain("hxxps://evil.example");
    expect(byTestId(container, "agent-panel")!.querySelector("a")).toBeNull();
    for (const key of [METRICS, TRACES]) expect(server.count(key)).toBe(1);
  });

  it("REQ-060-18 shows a badge for each drift warning and for the database size", async () => {
    const { container } = await withDashboard({
      [METRICS]: ok({
        ...metrics,
        db_size_bytes: 400 * 1024 * 1024,
        storage_warning: true,
        drift_warnings: ["fallback_rate_high", "p95_ms_high"],
      }),
      [TRACES]: ok([]),
    });
    expect(allByTestId(container, "agent-warning").map((b) => b.textContent)).toEqual([
      "⚠ storage_warning",
      "⚠ fallback_rate_high",
      "⚠ p95_ms_high",
    ]);
    expect(byTestId(container, "agent-traces-empty")).not.toBeNull();
  });

  it("REQ-060-18 shows a dash for what was not measured", async () => {
    const none = {
      p50_ms: null,
      p95_ms: null,
      guard_triggered_rate: null,
      offline_fallback_rate: null,
      tokens_per_successful_task: null,
      db_size_bytes: null,
    };
    const { container } = await withDashboard({ [METRICS]: ok({ ...metrics, turns: 0, ...none }), [TRACES]: ok([]) });
    expect(metric(container, "turns")).toBe("0");
    for (const name of ["offline_fallback_rate", "guard_triggered_rate", "tokens_per_successful_task", "db_size"]) {
      expect(metric(container, name)).toBe("-");
    }
    expect(metric(container, "p50 · p95")).toBe("- · -");
  });

  it("REQ-060-18 a missing or failing agent API leaves the dashboard usable", async () => {
    const { container } = await withDashboard({ [METRICS]: err(404, "not_found"), [TRACES]: err(500, "internal_error") });
    expect(byTestId(container, "agent-metrics-error")!.textContent).toBe("not available: not_found");
    expect(byTestId(container, "agent-traces-error")!.textContent).toBe("failed: internal_error");
    expect(byTestId(container, "admin-error")).toBeNull();
    expect(allByTestId(container, "notice-row")).toHaveLength(2);
  });

  it("REQ-060-18 a 403 ends the screen and stops further admin calls", async () => {
    const first = await withDashboard({ [METRICS]: err(403, "admin_forbidden"), [TRACES]: ok([agentRun]) });
    expect(first.container.textContent).toBe(ADMIN);
    expect(first.server.count(TRACES)).toBe(0);
    mounted?.unmount();

    const second = await withDashboard({ [METRICS]: ok(metrics), [TRACES]: err(403, "admin_forbidden") });
    expect(second.container.textContent).toBe(ADMIN);
    mounted?.unmount();

    const dashboard403 = await renderAdmin({ "GET /admin/dashboard": err(403, "admin_forbidden") });
    expect(dashboard403.server.calls).toHaveLength(1); // the agent API is not even asked
  });

  it("REQ-060-18 is loaded again with the dashboard", async () => {
    const { container, server } = await withDashboard({
      [METRICS]: [ok(metrics), ok({ ...metrics, turns: 43 })],
      [TRACES]: ok([]),
      "PUT /admin/clock": ok(dashboard().config),
    });
    await click(byTestId(container, "preset-clock_demo"));
    expect(server.count(METRICS)).toBe(2);
    expect(metric(container, "turns")).toBe("43");
  });
});

describe("highlight (REQ-050-6)", () => {
  it("REQ-050-6 highlight is a case-sensitive search and merges overlaps", () => {
    const body = "Apply now. apply later. Apply now.";
    expect(highlight(body, [{ target: "a", quote: "apply" }])).toEqual([
      { text: "Apply now. ", marks: [] },
      { text: "apply", marks: ["a"] },
      { text: " later. Apply now.", marks: [] },
    ]);
    expect(highlight(body, [{ target: "x", quote: "APPLY" }])).toEqual([{ text: body, marks: [] }]);
    const segs = highlight("abcdef", [
      { target: "p", quote: "abcd" },
      { target: "q", quote: "cdef" },
    ]);
    expect(segs).toEqual([
      { text: "ab", marks: ["p"] },
      { text: "cd", marks: ["p", "q"] },
      { text: "ef", marks: ["q"] },
    ]);
    expect(segs.map((s) => s.text).join("")).toBe("abcdef");
  });
});

describe("routing", () => {
  it("050 /admin mounts the admin app, other paths the user mini app", () => {
    expect(isAdminPath("/admin")).toBe(true);
    expect(isAdminPath("/admin/x")).toBe(true);
    expect(isAdminPath("/administrator")).toBe(false);
    expect(resolveRoute("/admin")?.id).toBe("admin");
    expect(resolveRoute("/")).toBeNull();
  });
});
