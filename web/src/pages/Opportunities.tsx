import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useApp } from "../app/context";
import { ExpiryCard } from "../components/ExpiryCard";
import { OpportunityCard } from "../components/OpportunityCard";
import { enableNotify, showNotifyButton } from "../lib/calendar";
import { openSourceLink } from "../telegram/port";

/** Home: expiry card + opportunity cards in server order (REQ-040-14). */
export function Opportunities() {
  const { t } = useTranslation();
  const app = useApp();
  const { api, opportunities, notify, dataVersion } = app;
  const [notifyBusy, setNotifyBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    if (opportunities === null) {
      api.getOpportunities(false).then(
        (list) => alive && app.setOpportunities(list),
        (err) => alive && app.fail(err),
      );
    }
    if (notify === null) {
      // Only drives the DT-040-33 button; a failure simply hides it.
      api.getNotify().then(
        (status) => alive && app.setNotify(status),
        () => {},
      );
    }
    return () => {
      alive = false;
    };
  }, [dataVersion]);

  const onEnableNotify = async () => {
    setNotifyBusy(true);
    try {
      const status = await enableNotify(app.port, api, app.wait);
      if (status) app.setNotify(status);
    } catch (err) {
      app.fail(err);
    } finally {
      setNotifyBusy(false);
    }
  };

  return (
    <main data-testid="home" className="flex flex-col gap-3 p-4">
      <div className="flex justify-end">
        <button type="button" data-testid="nav-profile" className="text-sm text-tg-link" onClick={() => app.navigate({ screen: "profile" })}>
          {t("nav.profile")}
        </button>
      </div>
      {app.me.profile?.selected && (
        <p data-testid="selected-note" className="rounded-lg bg-tg-secondary-bg p-2 text-sm">
          {t("profile.selected")}
        </p>
      )}
      {app.me.expiry && <ExpiryCard expiry={app.me.expiry} />}
      {showNotifyButton(app.port, notify) && (
        <button
          type="button"
          data-testid="notify-enable"
          disabled={notifyBusy}
          onClick={onEnableNotify}
          className="rounded-lg bg-tg-button px-4 py-2 text-tg-button-text disabled:opacity-50"
        >
          {t("notify.enable")}
        </button>
      )}
      {opportunities !== null && opportunities.length === 0 && (
        <p data-testid="home-empty" className="text-tg-hint">
          {t("home.empty")}
        </p>
      )}
      {opportunities?.map((o) => (
        <OpportunityCard
          key={o.notice.id}
          opportunity={o}
          onOpen={(id) => app.navigate({ screen: "notice", noticeId: id })}
          onOpenSource={(url) => openSourceLink(app.port, url)}
        />
      ))}
      <button
        type="button"
        data-testid="fraud-entry"
        className="mt-2 text-left text-sm text-tg-link underline"
        onClick={() => app.navigate({ screen: "fraud" })}
      >
        {t("fraud.entry")}
      </button>
    </main>
  );
}
