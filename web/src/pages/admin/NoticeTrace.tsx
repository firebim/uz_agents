/**
 * Decision trace of one notice (050 REQ-050-1~6·17): every version newest first with its
 * snapshot body (passed quotes highlighted), extraction record, quote checks, the values the
 * code read, events, and the eligibility aggregate of the current version.
 *
 * Everything is the stored record as the API returns it. `extraction_source` is shown
 * verbatim (`recorded` is never hidden or shown as `llm`, REQ-050-5, constitution 5).
 */
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../../api/client";
import { SourceLine } from "../../components/SourceLine";
import { openSourceLink, type TelegramPort } from "../../telegram/port";
import type { EligibilitySummary, NoticeTrace as Trace, QuoteCheck, VersionTrace } from "../../types/contracts";
import { isForbidden, type AdminApi } from "./adminApi";
import { foundIn, highlight } from "./highlight";

export interface NoticeTraceProps {
  api: AdminApi;
  port: TelegramPort;
  noticeId: string;
  onForbidden(): void;
}

export function NoticeTrace({ api, port, noticeId, onForbidden }: NoticeTraceProps) {
  const { t } = useTranslation();
  const [trace, setTrace] = useState<Trace | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api.getTrace(noticeId).then(
      (next) => alive && setTrace(next),
      (e: unknown) => {
        if (!alive) return;
        if (isForbidden(e)) onForbidden();
        else setError(e instanceof ApiError ? e.code : "network");
      },
    );
    return () => {
      alive = false;
    };
  }, [api, noticeId, onForbidden]);

  return (
    <main className="space-y-4 p-3 text-sm">
      <h1 className="text-lg font-semibold">{t("admin.trace")}</h1>
      <p className="font-mono">{noticeId}</p>
      {error && (
        <p role="alert" data-testid="admin-error" className="font-mono text-tg-destructive">
          ✗ {error}
        </p>
      )}
      {trace && (
        <>
          <SourceLine
            kind={trace.notice.source_kind}
            snapshotAt={trace.notice.snapshot_at}
            url={trace.notice.source_url}
            onOpen={(url) => openSourceLink(port, url)}
          />
          <p className="font-mono text-xs text-tg-hint">
            current_version={trace.notice.current_version ?? "-"} latest_version={trace.notice.latest_version}
          </p>
          {trace.eligibility && <Summary summary={trace.eligibility} />}
          {trace.versions.map((v) => (
            <Version key={v.version} version={v} />
          ))}
        </>
      )}
    </main>
  );
}

function Summary({ summary }: { summary: EligibilitySummary }) {
  return (
    <section data-testid="eligibility-summary" className="space-y-1 rounded bg-tg-secondary-bg p-2 font-mono text-xs">
      <div>
        version={summary.version} eligible={summary.counts.eligible} needs_check={summary.counts.needs_check}{" "}
        not_eligible={summary.counts.not_eligible}
      </div>
      <table className="w-full">
        <thead>
          <tr className="text-left text-tg-hint">
            <th>type</th>
            <th>group</th>
            <th>pass_count</th>
            <th>fail_count</th>
            <th>unknown_count</th>
            <th>codes</th>
          </tr>
        </thead>
        <tbody>
          {summary.conditions.map((c) => (
            <tr key={c.condition_id} data-testid="condition-stat" data-type={c.type}>
              <td>
                {c.type}
                {c.inferred ? " (inferred)" : ""}
              </td>
              <td>{c.group}</td>
              <td>{c.pass_count}</td>
              <td>{c.fail_count}</td>
              <td>{c.unknown_count}</td>
              <td>
                {Object.entries(c.codes)
                  .map(([code, n]) => `${code}:${n}`)
                  .join(", ")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

const ICON: Record<QuoteCheck["result"], string> = { passed: "✓", failed: "✗", dropped: "−", absent: "·" };

function Version({ version: v }: { version: VersionTrace }) {
  const passed = v.checks.filter((c) => c.result === "passed" && c.quote !== null);
  const segments = highlight(
    v.snapshot.body_text,
    passed.map((c) => ({ target: c.target, quote: c.quote! })),
  );
  return (
    <section
      data-testid="version"
      data-version={v.version}
      data-verification={v.verification}
      className="space-y-2 rounded border border-tg-hint p-2"
    >
      <header className="font-mono">
        v{v.version} {v.is_current ? "[current] " : ""}
        kind={v.kind ?? "-"} verification={v.verification}
        {v.reason_codes.length > 0 && <span data-testid="reason-codes"> reason_codes={v.reason_codes.join(", ")}</span>}
      </header>

      {v.run ? (
        <p className="font-mono text-xs">
          extraction_source=<span data-testid="extraction-source">{v.run.extraction_source}</span> model={v.run.model}{" "}
          prompt_version={v.run.prompt_version} duration_ms={v.run.duration_ms} run_id={v.run.run_id}
        </p>
      ) : (
        <p className="font-mono text-xs">run=-</p>
      )}

      <p className="font-mono text-xs text-tg-hint">
        fetched_at={v.snapshot.fetched_at} published_on={v.snapshot.published_on ?? "-"} content_hash=
        {v.snapshot.content_hash.slice(0, 12)}
      </p>
      <div lang="en" className="font-medium">
        {v.snapshot.html_title}
      </div>
      <pre data-testid="body" lang="en" className="whitespace-pre-wrap font-sans text-xs">
        {segments.map((s, i) =>
          s.marks.length > 0 ? (
            <mark key={i} data-testid="hl" data-targets={s.marks.join(" ")}>
              {s.text}
            </mark>
          ) : (
            <span key={i}>{s.text}</span>
          ),
        )}
      </pre>

      {v.checks.length > 0 && (
        <table className="w-full font-mono text-xs">
          <thead>
            <tr className="text-left text-tg-hint">
              <th>target</th>
              <th>result</th>
              <th>code</th>
              <th>quote</th>
            </tr>
          </thead>
          <tbody>
            {v.checks.map((c) => (
              <tr
                key={c.target}
                data-testid="check"
                data-target={c.target}
                data-result={c.result}
                className={c.result === "failed" ? "text-tg-destructive" : undefined}
              >
                <td>{c.target}</td>
                <td>
                  {ICON[c.result]} {c.result}
                </td>
                <td>{c.code ?? "-"}</td>
                <td lang="en">
                  {c.quote ?? "-"}
                  {c.result === "passed" && !foundIn(v.snapshot.body_text, c.quote) ? " (no highlight)" : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {v.rules_input && (
        <div data-testid="rules-input" className="space-y-1 font-mono text-xs">
          <div>
            open_on={v.rules_input.open_on ?? "-"} deadline={v.rules_input.deadline ?? "-"} deadline_may_change=
            {String(v.rules_input.deadline_may_change)} published_on={v.rules_input.published_on}
          </div>
          {v.rules_input.conditions.map((c) => (
            <div key={c.id}>
              group={c.group} {c.type} {JSON.stringify(c.params)}
            </div>
          ))}
        </div>
      )}

      {v.events.length > 0 && (
        <ul className="font-mono text-xs">
          {v.events.map((e) => (
            <li key={e.kind} data-testid="event">
              {e.kind} {e.old_deadline ?? "-"} → {e.new_deadline ?? "-"}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
