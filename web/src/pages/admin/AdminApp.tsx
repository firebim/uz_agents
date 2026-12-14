/**
 * Admin mini app (050 REQ-050-15): dashboard and decision trace inside the Telegram mini
 * app, reached at `/admin`. It authenticates with initData only (000 REQ-000-10·16); when
 * the API answers 403 the whole screen shows only `admin.forbidden`.
 *
 * No web storage and no browser clock: the business date comes from the dashboard's
 * `ConfigResponse` (000 REQ-000-5·6).
 */
import type { i18n as I18n } from "i18next";
import { useCallback, useEffect, useState } from "react";
import { I18nextProvider, useTranslation } from "react-i18next";
import { API_BASE_URL } from "../../api/client";
import { ClockBanner } from "../../components/ClockBanner";
import { initI18n, pickLanguage } from "../../i18n";
import { selectBrowserPort } from "../../telegram/select";
import { applyTheme, type TelegramPort } from "../../telegram/port";
import type { ConfigResponse, DashboardResponse } from "../../types/contracts";
import { createAdminApi, type AdminApi } from "./adminApi";
import { Dashboard } from "./Dashboard";
import { NoticeTrace } from "./NoticeTrace";
import type { Timers } from "./presets";

export interface AdminAppProps {
  /** `null`: outside Telegram (no initData, so no admin call is possible). */
  port: TelegramPort | null;
  api: AdminApi | null;
  i18n: I18n;
  timers?: Timers;
}

export function AdminApp(props: AdminAppProps) {
  return (
    <I18nextProvider i18n={props.i18n}>
      <Shell {...props} />
    </I18nextProvider>
  );
}

type View = { screen: "dashboard" } | { screen: "trace"; noticeId: string };

function Shell({ port, api, i18n, timers }: AdminAppProps) {
  const { t } = useTranslation();
  const [view, setView] = useState<View>({ screen: "dashboard" });
  const [forbidden, setForbidden] = useState(false);
  const [config, setConfig] = useState<ConfigResponse | null>(null);

  useEffect(() => {
    if (!port) return;
    port.ready();
    port.expand();
    void i18n.changeLanguage(pickLanguage(port.languageCode()));
    const paint = () => applyTheme(port.theme());
    paint();
    return port.onThemeChanged(paint);
  }, [port, i18n]);

  const back = useCallback(() => setView({ screen: "dashboard" }), []);
  useEffect(() => {
    if (!port || view.screen !== "trace") return;
    port.backButton.show();
    port.backButton.onClick(back);
    return () => {
      port.backButton.offClick(back);
      port.backButton.hide();
    };
  }, [port, view.screen, back]);

  const onForbidden = useCallback(() => setForbidden(true), []);
  const onConfig = useCallback((d: DashboardResponse) => setConfig(d.config), []);

  if (!port || !api) {
    return (
      <p role="alert" data-testid="admin-gate" className="p-4">
        {t("gate.open_in_telegram")}
      </p>
    );
  }
  if (forbidden) {
    return (
      <p role="alert" data-testid="admin-forbidden" className="p-4">
        {t("admin.forbidden")}
      </p>
    );
  }
  return (
    <div className="min-h-screen bg-tg-bg text-tg-text">
      <ClockBanner demoDate={config?.demo_mode ? config.today : null} mock={port.kind === "mock"} />
      {view.screen === "dashboard" ? (
        <Dashboard
          api={api}
          port={port}
          timers={timers}
          onForbidden={onForbidden}
          onConfig={onConfig}
          onOpenTrace={(noticeId) => setView({ screen: "trace", noticeId })}
        />
      ) : (
        <>
          <button type="button" data-testid="back" className="px-3 pt-2 text-tg-link" onClick={back}>
            ← {t("admin.dashboard")}
          </button>
          <NoticeTrace api={api} port={port} noticeId={view.noticeId} onForbidden={onForbidden} />
        </>
      )}
    </div>
  );
}

/** Browser entry for `/admin`: picks the Telegram wrapper like the user mini app. */
export function AdminEntry() {
  const [port, setPort] = useState<TelegramPort | null | undefined>(undefined);
  useEffect(() => {
    selectBrowserPort().then(setPort, () => setPort(null));
  }, []);
  if (port === undefined) return null;
  const api = port ? createAdminApi({ baseUrl: API_BASE_URL, authHeader: () => port.authHeader() }) : null;
  return <AdminApp port={port} api={api} i18n={initI18n()} />;
}

export default AdminEntry;
