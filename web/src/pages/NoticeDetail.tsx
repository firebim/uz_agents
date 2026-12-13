import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useApp } from "../app/context";
import { isNotFound, isProfileRequired, isUnauthorized } from "../app/flows";
import { CalendarButton } from "../components/CalendarButton";
import { ConditionRow } from "../components/ConditionRow";
import { DateLine } from "../components/DateLine";
import { Quote } from "../components/Quote";
import { SourceLine } from "../components/SourceLine";
import { StatusBadge } from "../components/StatusBadge";
import { badgeView } from "../lib/display";
import { isSafeLink, openSourceLink } from "../telegram/port";
import type { NoticeDetail as NoticeDetailData, OnList, Opportunity } from "../types/contracts";

/**
 * Notice detail (REQ-040-15~19). Title, source, documents, `calendar_url` and source link
 * come from `NoticeDetail`; badge, date line, condition rows and self-report from the
 * notice's `Opportunity`.
 */
export function NoticeDetail({ noticeId }: { noticeId: string }) {
  const { t } = useTranslation();
  const app = useApp();
  const [detail, setDetail] = useState<NoticeDetailData | null>(null);
  /** `undefined` = loading, `null` = no `Opportunity` for this notice. */
  const [opportunity, setOpportunity] = useState<Opportunity | null | undefined>(undefined);
  const [reporting, setReporting] = useState(false);

  useEffect(() => {
    let alive = true;
    setDetail(null);
    setOpportunity(undefined);
    const cached = app.opportunities?.find((o) => o.notice.id === noticeId);
    // REQ-040-16: not in the home list (e.g. opened from a deep link) → fetch with
    // `include_closed=true` together with the notice.
    const opp: Promise<Opportunity | null> = cached
      ? Promise.resolve(cached)
      : app.api.getOpportunities(true).then(
          (list) => list.find((o) => o.notice.id === noticeId) ?? null,
          (err) => {
            if (isUnauthorized(err) || isProfileRequired(err)) throw err;
            return null; // badge, rows and calendar are hidden
          },
        );
    Promise.all([app.api.getNotice(noticeId), opp]).then(
      ([d, o]) => {
        if (!alive) return;
        setDetail(d);
        setOpportunity(o);
      },
      (err) => {
        if (!alive) return;
        if (isNotFound(err)) {
          app.flash("error.generic"); // REQ-040-19
          app.goHome();
        } else {
          app.fail(err);
        }
      },
    );
    return () => {
      alive = false;
    };
    // Re-read after a profile change (REQ-040-13).
  }, [noticeId, app.dataVersion]);

  const selfReport = async (value: OnList | null) => {
    if (!opportunity) return;
    const previous = opportunity;
    setReporting(true);
    setOpportunity({ ...opportunity, on_list: value });
    try {
      const next = await app.api.putSelfReport(noticeId, value);
      setOpportunity(next);
      app.updateOpportunity(next);
    } catch (err) {
      setOpportunity(previous); // REQ-040-18
      if (isUnauthorized(err) || isProfileRequired(err)) app.fail(err);
      else app.flash("error.generic");
    } finally {
      setReporting(false);
    }
  };

  if (detail === null || opportunity === undefined) return <main data-testid="notice-loading" className="p-4" />;

  const openSource = (url: string) => openSourceLink(app.port, url);
  const closed = opportunity?.notice.phase === "closed";
  const calendar =
    opportunity && badgeView(opportunity.eligibility).calendarAllowed && detail.calendar_url
      ? detail.calendar_url
      : null;
  const noDocuments = detail.documents.length === 0 && detail.submit_where === null;

  return (
    <main data-testid="notice-detail" data-notice={detail.id} className="flex flex-col gap-3 p-4">
      <SourceLine kind={detail.source_kind} snapshotAt={detail.snapshot_at} url={detail.source_url} onOpen={openSource} />
      <h1 className="text-lg font-semibold">{detail.title}</h1>
      {opportunity ? (
        <>
          <StatusBadge eligibility={opportunity.eligibility} />
          <DateLine notice={opportunity.notice} />
        </>
      ) : (
        detail.deadline && (
          <div data-testid="date-line" className="text-sm">
            {t("notice.deadline", { date: detail.deadline })}
          </div>
        )
      )}
      {detail.deadline_may_change && (
        <p data-testid="may-change" className="text-sm text-tg-hint">
          {t("notice.may_change")}
        </p>
      )}
      {calendar && <CalendarButton noticeId={detail.id} calendarUrl={calendar} />}
      {opportunity && (
        <ul className="divide-y divide-tg-secondary-bg">
          {opportunity.eligibility.conditions.map((c) => (
            <ConditionRow
              key={c.condition_id}
              condition={c}
              variant="detail"
              onList={opportunity.on_list}
              closed={closed}
              selfReportBusy={reporting}
              onSelfReport={selfReport}
              onOpenProfile={() => app.navigate({ screen: "profile" })}
              sourceUrl={detail.source_url}
              onOpenSource={openSource}
            />
          ))}
        </ul>
      )}
      <section data-testid="documents" className="rounded-lg bg-tg-secondary-bg p-3">
        <h2 className="text-sm font-semibold">{t("notice.documents")}</h2>
        {detail.documents.map((doc, i) => (
          <Quote key={i} text={doc} />
        ))}
        {detail.submit_where !== null && <Quote text={detail.submit_where} />}
        {noDocuments && isSafeLink(detail.source_url) && (
          <button type="button" className="mt-1 text-sm text-tg-link underline" onClick={() => openSource(detail.source_url)}>
            {t("common.source_link")}
          </button>
        )}
      </section>
    </main>
  );
}
