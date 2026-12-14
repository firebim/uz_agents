/**
 * Demo presets (050 §3.4) and their runner (REQ-050-16).
 *
 * A preset sends `PUT /admin/clock`, then each job in order. After a job is accepted the
 * runner reads `GET /admin/dashboard` every 3 s until that `run_id` is no longer `running`.
 * It stops (and reports the code) on a non-2xx answer, a `failed`/`abandoned` run or after
 * 5 minutes. Presets without jobs (`clock_demo`, `clock_system`) only set the clock.
 *
 * Timing goes through injected timers, never the browser clock (000 REQ-000-7).
 */
import { ApiError } from "../../api/client";
import type { JobDisplayStatus, JobName, PipelineRunRequest } from "../../types/contracts";
import type { AdminApi } from "./adminApi";

export interface PresetJob {
  job: JobName;
  body?: PipelineRunRequest;
}

export interface Preset {
  name: string;
  /** `PUT /admin/clock` value; `null` clears the demo date. */
  date: string | null;
  jobs: PresetJob[];
}

const pipeline = (mode: "snapshot" | "demo_fixture", path: string): PresetJob => ({
  job: "pipeline",
  body: { mode, path, llm: "recorded" }, // every preset is `recorded` (010 REQ-010-11)
});

/** 050 §3.4, in table order. */
export const PRESETS: readonly Preset[] = [
  { name: "replay_2026", date: "2026-10-08", jobs: [pipeline("snapshot", "229236"), pipeline("snapshot", "231352")] },
  { name: "demo_open", date: "2027-07-04", jobs: [pipeline("demo_fixture", "welding-2027-v1")] },
  { name: "demo_d7", date: "2027-07-07", jobs: [{ job: "remind" }] },
  { name: "demo_change", date: "2027-07-10", jobs: [pipeline("demo_fixture", "welding-2027-v2")] },
  { name: "demo_fabricated", date: "2027-07-10", jobs: [pipeline("demo_fixture", "welding-2027-v3-fabricated")] },
  { name: "clock_demo", date: "2027-07-04", jobs: [] },
  { name: "clock_system", date: null, jobs: [] },
];

export const POLL_MS = 3_000;
export const TIMEOUT_MS = 5 * 60_000;

export interface Timers {
  set(fn: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

export const browserTimers: Timers = {
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
};

export type PresetStep =
  | { kind: "clock"; date: string | null }
  | { kind: "accepted"; job: JobName; runId: string }
  | { kind: "polled"; runId: string; status: JobDisplayStatus | "pending" };

export type PresetResult = { ok: true; runIds: string[] } | { ok: false; code: string; runIds: string[] };

export interface RunPresetOptions {
  timers?: Timers;
  onStep?: (step: PresetStep) => void;
}

const wait = (timers: Timers, ms: number) => new Promise<void>((resolve) => void timers.set(resolve, ms));

/** REQ-050-16. Resolves with the first stop reason, or `ok` when every call finished. */
export async function runPreset(api: AdminApi, preset: Preset, opts: RunPresetOptions = {}): Promise<PresetResult> {
  const timers = opts.timers ?? browserTimers;
  const runIds: string[] = [];
  const fail = (code: string): PresetResult => ({ ok: false, code, runIds });
  const codeOf = (e: unknown) => (e instanceof ApiError ? e.code : "network");

  try {
    await api.putClock(preset.date);
  } catch (e) {
    return fail(codeOf(e));
  }
  opts.onStep?.({ kind: "clock", date: preset.date });

  for (const step of preset.jobs) {
    let runId: string;
    try {
      runId = (await api.runJob(step.job, step.body)).run_id;
    } catch (e) {
      return fail(codeOf(e));
    }
    runIds.push(runId);
    opts.onStep?.({ kind: "accepted", job: step.job, runId });

    let timedOut = false;
    const deadline = timers.set(() => {
      timedOut = true;
    }, TIMEOUT_MS);
    try {
      for (;;) {
        await wait(timers, POLL_MS);
        if (timedOut) return fail("timeout");
        let status: JobDisplayStatus | "pending";
        try {
          const dashboard = await api.getDashboard();
          // The row may not be written yet right after 202: keep waiting.
          status = dashboard.runs.find((r) => r.run_id === runId)?.display_status ?? "pending";
        } catch (e) {
          return fail(codeOf(e));
        }
        opts.onStep?.({ kind: "polled", runId, status });
        if (status === "failed" || status === "abandoned") return fail(status);
        if (status === "succeeded") break;
        if (timedOut) return fail("timeout");
      }
    } finally {
      timers.clear(deadline);
    }
  }
  return { ok: true, runIds };
}
