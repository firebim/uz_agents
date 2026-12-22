/**
 * Agency dashboard (050 REQ-050-7~10·15~17): notice table with counts, reach and post→alert
 * lag, recent job runs, agent metrics (060), the seven demo presets and the demo reset (behind a confirm panel).
 *
 * Contract values (states, codes, field names, preset names) are shown as-is, never
 * translated (REQ-050-15). Only aggregates are shown: no person appears here.
 */
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../../api/client";
import { SourceLine } from "../../components/SourceLine";
import { openSourceLink, type TelegramPort } from "../../telegram/port";
import type { DashboardResponse, DemoResetResult, JobRunView, NoticeStat } from "../../types/contracts";
import { isForbidden, type AdminApi } from "./adminApi";
import { AgentMetricsPanel } from "./AgentMetricsPanel";
import { PRESETS, runPreset, type Preset, type PresetStep, type Timers } from "./presets";

export interface DashboardProps {
  api: AdminApi;
  port: TelegramPort;
  onOpenTrace(noticeId: string): void;
  onForbidden(): void;
  onConfig?(dashboard: DashboardResponse): void;
  timers?: Timers;
}

type Busy = { kind: "idle" } | { kind: "preset"; name: string } | { kind: "reset" };

const codeOf = (e: unknown) => (e instanceof ApiError ? e.code : "network");

export function Dashboard({ api, port, onOpenTrace, onForbidden, onConfig, timers }: DashboardProps) {
  const { t } = useTranslation();
  const [data, setData] = useState<DashboardResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<Busy>({ kind: "idle" });
  const [steps, setSteps] = useState<PresetStep[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [reset, setReset] = useState<DemoResetResult | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await api.getDashboard();
      setData(next);
      onConfig?.(next);
    } catch (e) {
      if (isForbidden(e)) onForbidden();
      else setError(codeOf(e));
    }
  }, [api, onForbidden, onConfig]);

  useEffect(() => {
    void load();
  }, [load]);

  const press = async (preset: Preset) => {
    setBusy({ kind: "preset", name: preset.name });
    setError(null);
    setSteps([]);
    const result = await runPreset(api, preset, {
      timers,
      onStep: (s) => setSteps((prev) => [...prev, s]),
    });
    setBusy({ kind: "idle" });
    if (!result.ok) {
      // 403: the whole screen becomes admin.forbidden; no further admin call.
      if (result.code === "admin_forbidden") return onForbidden();
      setError(result.code);
    }
    await load();
  };

  const confirmReset = async () => {
    setConfirming(false);
    setBusy({ kind: "reset" });
    setError(null);
    try {
      setReset(await api.resetDemo());
    } catch (e) {
      setBusy({ kind: "idle" });
      if (isForbidden(e)) return onForbidden();
      setError(codeOf(e));
    }
    setBusy({ kind: "idle" });
    await load();
  };

  const disabled = busy.kind !== "idle";
  return (
    <main className="space-y-4 p-3 text-sm">
      <h1 className="text-lg font-semibold">{t("admin.dashboard")}</h1>

      {error && (
        <p role="alert" data-testid="admin-error" className="font-mono text-tg-destructive">
          ✗ {error}
        </p>
      )}

      <section aria-label="presets" className="space-y-2">
        <h2 className="font-medium">{t("admin.run")}</h2>
        <div className="flex flex-wrap gap-2">
          {PRESETS.map((p) => (
            <button
              key={p.name}
              type="button"
              data-testid={`preset-${p.name}`}
              disabled={disabled}
              className="rounded bg-tg-button px-2 py-1 font-mono text-tg-button-text disabled:opacity-50"
              onClick={() => void press(p)}
            >
              {p.name}
            </button>
          ))}
        </div>
        {busy.kind === "preset" && (
          <p data-testid="preset-running" className="font-mono text-tg-hint">
            {busy.name} … {steps.length > 0 ? describe(steps[steps.length - 1]!) : ""}
          </p>
        )}
      </section>

      <section aria-label="reset" className="space-y-2">
        {!confirming ? (
          <button
            type="button"
            data-testid="reset"
            disabled={disabled}
            className="rounded border border-tg-destructive px-2 py-1 text-tg-destructive disabled:opacity-50"
            onClick={() => setConfirming(true)}
          >
            {t("admin.reset")}
          </button>
        ) : (
          <div role="alertdialog" data-testid="confirm-reset" className="space-y-2 rounded bg-tg-secondary-bg p-2">
            <p>{t("admin.confirm_reset")}</p>
            <div className="flex gap-2">
              <button
                type="button"
                data-testid="confirm-reset-yes"
                className="rounded bg-tg-destructive px-2 py-1 text-tg-button-text"
                onClick={() => void confirmReset()}
              >
                {t("admin.reset")}
              </button>
              <button
                type="button"
                data-testid="confirm-reset-no"
                aria-label="cancel"
                className="rounded border px-2 py-1"
                onClick={() => setConfirming(false)}
              >
                ✕
              </button>
            </div>
          </div>
        )}
        {reset && (
          <p data-testid="reset-result" className="font-mono text-tg-hint">
            notices_deleted={reset.notices_deleted} users_reset={reset.users_reset}
          </p>
        )}
      </section>

      {data && (
        <>
          <section aria-label="users" data-testid="users" className="font-mono text-tg-hint">
            notifier_mode={data.notifier_mode} · profiles={data.users.profiles} · dm_allowed=
            {data.users.dm_allowed} · selected={data.users.selected}
          </section>
          <section aria-label="notices" className="space-y-2">
            {data.notices.map((n) => (
              <NoticeRow key={n.id} notice={n} port={port} disabled={disabled} onOpenTrace={onOpenTrace} />
            ))}
          </section>
          <section aria-label="runs">
            <RunTable runs={data.runs} />
          </section>
          <AgentMetricsPanel api={api} onForbidden={onForbidden} revision={data} />
        </>
      )}
    </main>
  );
}

function describe(step: PresetStep): string {
  switch (step.kind) {
    case "clock":
      return `clock=${step.date ?? "null"}`;
    case "accepted":
      return `${step.job} ${step.runId}`;
    case "polled":
      return `${step.runId} ${step.status}`;
  }
}

const show = (v: unknown) => (v === null || v === undefined ? "-" : String(v));

function NoticeRow({
  notice,
  port,
  disabled,
  onOpenTrace,
}: {
  notice: NoticeStat;
  port: TelegramPort;
  /** A preset or reset is running: stay on the dashboard so its polling is not orphaned. */
  disabled: boolean;
  onOpenTrace(id: string): void;
}) {
  const { t } = useTranslation();
  return (
    <article data-testid="notice-row" data-id={notice.id} className="space-y-1 rounded bg-tg-secondary-bg p-2">
      <div className="font-medium" lang="en">
        {notice.title}
      </div>
      {/* DT-000-12~15 source label and the original link on every notice row (REQ-050-17). */}
      <SourceLine
        kind={notice.source_kind}
        snapshotAt={notice.snapshot_at}
        url={notice.source_url}
        onOpen={(url) => openSourceLink(port, url)}
      />
      <dl className="grid grid-cols-2 gap-x-2 font-mono text-xs">
        <dt>id</dt>
        <dd>{notice.id}</dd>
        <dt>state</dt>
        <dd data-testid="state">{notice.state}</dd>
        <dt>version</dt>
        <dd>
          {show(notice.current_version)} / {notice.latest_version}
        </dd>
        {notice.latest_reason_codes && (
          <>
            <dt>latest_reason_codes</dt>
            <dd data-testid="latest-reason-codes">{notice.latest_reason_codes.join(", ")}</dd>
          </>
        )}
        <dt>published_on</dt>
        <dd>{show(notice.published_on)}</dd>
        <dt>open_on · deadline</dt>
        <dd>
          {show(notice.open_on)} · {show(notice.deadline)}
        </dd>
        <dt>phase · days_left</dt>
        <dd>
          {show(notice.phase)} · {show(notice.days_left)}
        </dd>
        {notice.counts && (
          <>
            <dt>counts</dt>
            <dd data-testid="counts">
              eligible={notice.counts.eligible} needs_check={notice.counts.needs_check} not_eligible=
              {notice.counts.not_eligible}
            </dd>
          </>
        )}
        {notice.reach && (
          <>
            <dt>reach</dt>
            <dd data-testid="reach">
              targets={notice.reach.targets} reached={notice.reach.reached} unknown={notice.reach.unknown}{" "}
              in_progress={notice.reach.in_progress} blocked={notice.reach.blocked} failed={notice.reach.failed}{" "}
              not_sent={notice.reach.not_sent} not_sent_no_dm={notice.reach.not_sent_no_dm}
            </dd>
          </>
        )}
        <dt>first_sent_on · lag_days</dt>
        <dd data-testid="lag">
          {show(notice.first_sent_on)} · {show(notice.lag_days)}
        </dd>
      </dl>
      <button
        type="button"
        data-testid="open-trace"
        disabled={disabled}
        className="text-tg-link underline disabled:opacity-50"
        onClick={() => onOpenTrace(notice.id)}
      >
        {t("admin.trace")}
      </button>
    </article>
  );
}

function RunTable({ runs }: { runs: JobRunView[] }) {
  return (
    <table className="w-full font-mono text-xs">
      <thead>
        <tr className="text-left text-tg-hint">
          <th>job</th>
          <th>trigger</th>
          <th>business_date</th>
          <th>display_status</th>
          <th>error_code</th>
          <th>notify_report.sent</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => (
          <tr key={r.run_id} data-testid="run-row" data-status={r.display_status}>
            <td>
              {r.job}
              {r.request?.path ? ` ${r.request.path}` : ""}
            </td>
            <td>{r.trigger}</td>
            <td>{r.business_date}</td>
            <td>
              {r.display_status === "failed" || r.display_status === "abandoned" ? "✗ " : ""}
              {r.display_status}
            </td>
            <td>{show(r.error_code)}</td>
            <td>{show(r.notify_report?.sent)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
