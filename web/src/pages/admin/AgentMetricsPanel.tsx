/**
 * Agent metrics of the last 24 h, drift warnings and the newest traces (060 REQ-060-18·19).
 *
 * Only counts, rates and codes, shown as-is like the rest of the dashboard (050 REQ-050-15).
 * Text of a trace goes through `defang` into a text node. The panel is an extra: if its API is
 * missing (404) or fails, it says so and the dashboard goes on. A 403 ends the whole screen.
 */
import { useEffect, useState } from "react";
import { ApiError } from "../../api/client";
import { formatSnapshotAt } from "../../lib/clock";
import type { AgentMetricsResponse, AgentRunSummary } from "../../types/contracts";
import { defang } from "../playground/defang";
import { isForbidden, type AdminApi } from "./adminApi";

type Loaded<T> = { state: "loading" } | { state: "ok"; value: T } | { state: "failed"; status: number; code: string };

const LOADING = { state: "loading" } as const;

/** The value or the reason there is none. Only a 403 is thrown. */
async function attempt<T>(request: Promise<T>): Promise<Loaded<T>> {
  try {
    return { state: "ok", value: await request };
  } catch (e) {
    if (isForbidden(e)) throw e;
    return e instanceof ApiError
      ? { state: "failed", status: e.status, code: e.code }
      : { state: "failed", status: 0, code: "network" };
  }
}

const show = (v: number | null) => (v === null ? "-" : String(Math.round(v)));
const ms = (v: number | null) => (v === null ? "-" : `${Math.round(v)} ms`);
const percent = (v: number | null) => (v === null ? "-" : `${(v * 100).toFixed(1)}%`);
const megabytes = (v: number | null) => (v === null ? "-" : `${(v / 1024 / 1024).toFixed(1)} MB`);

export interface AgentMetricsPanelProps {
  api: AdminApi;
  onForbidden(): void;
  /** Any value that changes when the dashboard was loaded again: the panel follows it. */
  revision: unknown;
}

export function AgentMetricsPanel({ api, onForbidden, revision }: AgentMetricsPanelProps) {
  const [metrics, setMetrics] = useState<Loaded<AgentMetricsResponse>>(LOADING);
  const [traces, setTraces] = useState<Loaded<AgentRunSummary[]>>(LOADING);

  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        // One after the other: after a 403 no further admin call is made.
        const nextMetrics = await attempt(api.fetchAgentMetrics());
        if (!current) return;
        setMetrics(nextMetrics);
        const nextTraces = await attempt(api.fetchAgentTraces());
        if (current) setTraces(nextTraces);
      } catch {
        if (current) onForbidden();
      }
    };
    void load();
    return () => {
      current = false;
    };
  }, [api, onForbidden, revision]);

  return (
    <section aria-label="agent" data-testid="agent-panel" className="space-y-2 rounded bg-tg-secondary-bg p-2">
      <h2 className="font-mono font-medium">agent metrics (24h)</h2>
      {metrics.state === "failed" && <Unavailable testId="agent-metrics-error" {...metrics} />}
      {metrics.state === "ok" && <Metrics m={metrics.value} />}
      {traces.state === "failed" && <Unavailable testId="agent-traces-error" {...traces} />}
      {traces.state === "ok" && <Traces runs={traces.value} />}
    </section>
  );
}

function Unavailable({ testId, status, code }: { testId: string; status: number; code: string }) {
  return (
    <p data-testid={testId} className="font-mono text-xs text-tg-hint">
      {status === 404 ? "not available" : "failed"}: {defang(code)}
    </p>
  );
}

function Metrics({ m }: { m: AgentMetricsResponse }) {
  const warnings = [...(m.storage_warning ? ["storage_warning"] : []), ...m.drift_warnings];
  const facts: [string, string][] = [
    ["turns", String(m.turns)],
    ["offline_fallback_rate", percent(m.offline_fallback_rate)],
    ["guard_triggered_rate", percent(m.guard_triggered_rate)],
    ["p50 · p95", `${ms(m.p50_ms)} · ${ms(m.p95_ms)}`],
    ["tokens_per_successful_task", show(m.tokens_per_successful_task)],
    ["playground_budget", `${m.playground_budget.live_count} / ${m.playground_budget.daily_limit}`],
    ["db_size", megabytes(m.db_size_bytes)],
  ];
  return (
    <>
      <ul data-testid="agent-warnings" className="flex flex-wrap gap-1 font-mono text-xs">
        {warnings.length === 0 ? (
          <li className="text-tg-hint">✓ no warnings</li>
        ) : (
          warnings.map((code) => (
            <li
              key={code}
              data-testid="agent-warning"
              className="rounded border border-tg-destructive px-2 py-0.5 text-tg-destructive"
            >
              ⚠ {defang(code)}
            </li>
          ))
        )}
      </ul>
      <dl data-testid="agent-metrics" className="grid grid-cols-2 gap-x-2 font-mono text-xs">
        {facts.map(([name, value]) => (
          <div key={name} className="contents">
            <dt>{name}</dt>
            <dd data-metric={name}>{value}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

function Traces({ runs }: { runs: AgentRunSummary[] }) {
  if (runs.length === 0) {
    return (
      <p data-testid="agent-traces-empty" className="font-mono text-xs text-tg-hint">
        no traces
      </p>
    );
  }
  return (
    <ol data-testid="agent-traces" className="space-y-1 font-mono text-xs">
      {runs.map((run) => {
        const failed = run.status === "error" || run.status === "abandoned";
        const details = [
          `${run.mode}/${run.channel}`,
          run.lang,
          run.answer_type ?? "-",
          ms(run.total_ms),
          `${(run.usage.input_tokens ?? 0) + (run.usage.output_tokens ?? 0)} tok`,
          ...run.guard_flags,
          ...(run.error_code ? [run.error_code] : []),
        ];
        return (
          <li key={run.trace_id} data-testid="agent-trace-row" data-status={run.status} className="break-all">
            <span className="text-tg-hint">{formatSnapshotAt(run.started_at)}</span>{" "}
            <span className={failed ? "text-tg-destructive" : undefined}>
              {failed ? "✗ " : ""}
              {run.status}
            </span>{" "}
            {defang(details.join(" · "))}
          </li>
        );
      })}
    </ol>
  );
}
