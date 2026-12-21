/**
 * The steps of one turn (060 REQ-060-19). Everything that comes from the trace is a text node
 * that went through `defang`: this component makes no link and sets no markup, so a payload
 * with HTML in it is shown as written.
 */
import type { AgentStep, AgentTraceDetail } from "../../types/contracts";
import { defang, traceText } from "./defang";
import type { PlaygroundStrings } from "./strings";

const STATUS_MARK: Record<AgentStep["status"], string> = { ok: "✓", blocked: "⛔", error: "✗" };

function byRound(steps: readonly AgentStep[]): [number, AgentStep[]][] {
  const rounds = new Map<number, AgentStep[]>();
  for (const step of steps) rounds.set(step.round_seq, [...(rounds.get(step.round_seq) ?? []), step]);
  return [...rounds];
}

export function TraceViewer({ trace, s }: { trace: AgentTraceDetail | null; s: PlaygroundStrings }) {
  if (!trace) {
    return (
      <p data-testid="trace-empty" className="text-sm text-tg-hint">
        {s.traceEmpty}
      </p>
    );
  }
  const { run, steps } = trace;
  const { usage } = run;
  const longest = Math.max(1, ...steps.map((step) => step.duration_ms));
  const facts: [string, string][] = [
    ["status", run.status],
    ["total", run.total_ms === null ? "-" : `${run.total_ms} ms`],
    ["llm / tool / guard", `${usage.llm_ms ?? 0} / ${usage.tool_ms ?? 0} / ${usage.guard_ms ?? 0} ms`],
    [
      "tokens in / out / cached",
      `${usage.input_tokens ?? 0} / ${usage.output_tokens ?? 0} / ${usage.cached_tokens ?? 0}`,
    ],
    ["model", run.model],
    ["prompt", run.prompt_version],
    ["trace_id", run.trace_id],
    ...(run.error_code ? [["error", run.error_code] as [string, string]] : []),
  ];
  return (
    <div data-testid="trace" className="flex flex-col gap-3">
      <dl data-testid="trace-run" className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        {facts.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-tg-hint">{name}</dt>
            <dd className="break-all font-mono">{defang(value)}</dd>
          </div>
        ))}
      </dl>
      <ul data-testid="trace-flags" className="flex flex-wrap gap-1 text-xs">
        {run.guard_flags.length === 0 ? (
          <li className="text-tg-hint">{s.noFlags}</li>
        ) : (
          run.guard_flags.map((flag) => (
            <li key={flag} className="rounded border border-tg-destructive px-2 py-0.5 text-tg-destructive">
              {defang(flag)}
            </li>
          ))
        )}
      </ul>
      {byRound(steps).map(([round, inRound]) => (
        <section key={round} data-testid="trace-round" className="flex flex-col gap-2">
          <h3 className="text-xs font-semibold text-tg-hint">
            {s.round} {round}
          </h3>
          <ol className="flex flex-col gap-2">
            {inRound.map((step) => (
              <Step key={step.seq} step={step} longest={longest} s={s} />
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}

function Step({ step, longest, s }: { step: AgentStep; longest: number; s: PlaygroundStrings }) {
  const attrs = Object.entries(step.attrs);
  return (
    <li data-testid="trace-step" className="rounded bg-tg-bg p-2 text-xs">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className={step.status === "ok" ? "text-tg-hint" : "text-tg-destructive"}>
          {STATUS_MARK[step.status]} {step.status}
        </span>
        <span className="text-tg-hint">{step.kind}</span>
        <span className="break-all font-mono font-semibold">{defang(step.name)}</span>
        <span className="ml-auto tabular-nums">{step.duration_ms} ms</span>
      </div>
      <div aria-hidden="true" className="mt-1 h-1 rounded bg-tg-secondary-bg">
        <div
          className="h-1 rounded bg-tg-button"
          style={{ width: `${Math.round((step.duration_ms / longest) * 100)}%` }}
        />
      </div>
      {attrs.length > 0 && (
        <ul className="mt-1 text-tg-hint">
          {attrs.map(([name, value]) => (
            <li key={name} className="break-all font-mono">
              {defang(name)}: {traceText(value)}
            </li>
          ))}
        </ul>
      )}
      {step.payload !== null && (
        <details className="mt-1">
          <summary className="cursor-pointer">{s.payload}</summary>
          <pre
            data-testid="trace-payload"
            className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-all rounded bg-tg-secondary-bg p-2 font-mono"
          >
            {traceText(step.payload)}
          </pre>
        </details>
      )}
    </li>
  );
}
