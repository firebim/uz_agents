import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useApp } from "../app/context";
import { addToCalendar } from "../lib/calendar";

/** REQ-040-20, DT-040-34~37. Disabled while a request for this notice is running. */
export function CalendarButton({ noticeId, calendarUrl }: { noticeId: string; calendarUrl: string }) {
  const { t } = useTranslation();
  const app = useApp();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);

  const onClick = async () => {
    setBusy(true);
    setResult(null);
    try {
      const outcome = await addToCalendar({ port: app.port, api: app.api, noticeId, calendarUrl, wait: app.wait });
      if (outcome === "sent") setResult("notice.calendar_sent");
      else if (outcome === "error") setResult("error.generic");
    } catch (err) {
      app.fail(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <button
        type="button"
        data-testid="calendar-button"
        disabled={busy}
        onClick={onClick}
        className="w-full rounded-lg bg-tg-button px-4 py-2 text-tg-button-text disabled:opacity-50"
      >
        {t("notice.calendar")}
      </button>
      {result && (
        <p role="status" data-testid="calendar-result" className="mt-1 text-sm text-tg-hint">
          {t(result)}
        </p>
      )}
    </div>
  );
}
