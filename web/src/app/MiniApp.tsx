/**
 * User mini app shell (040): boot, navigation stack, Telegram BackButton, demo banner,
 * waking/retry banner and the shared state screens read through `AppContext`.
 *
 * Profile and eligibility live in React state only, never in web storage (REQ-040-25).
 */
import type { i18n as I18n } from "i18next";
import { useCallback, useEffect, useRef, useState } from "react";
import { I18nextProvider, useTranslation } from "react-i18next";
import type { ApiClient, SlowState } from "../api/client";
import { ClockBanner } from "../components/ClockBanner";
import { askWriteAccessAfterOnboarding, sleep, type Sleep } from "../lib/calendar";
import { Fraud } from "../pages/Fraud";
import { Gate } from "../pages/Gate";
import { NoticeDetail } from "../pages/NoticeDetail";
import { Onboarding } from "../pages/Onboarding";
import { Opportunities } from "../pages/Opportunities";
import { Profile } from "../pages/Profile";
import { applyTheme, type TelegramPort } from "../telegram/port";
import type {
  ConfigResponse,
  Lang,
  MeResponse,
  NotifyStatus,
  Opportunity,
  ProfileInput,
} from "../types/contracts";
import { AppContext, type AppActions, type AppState, type Route } from "./context";
import {
  boot,
  errorKey,
  isProfileRequired,
  isUnauthorized,
  profileErrorFields,
  replaceOpportunity,
  type FieldErrors,
} from "./flows";

export interface MiniAppProps {
  /** `null` = outside Telegram without MockWebApp (DT-040-3). */
  port: TelegramPort | null;
  api: ApiClient | null;
  /** `location.search` (for `?notice=`). */
  search: string;
  i18n: I18n;
  /** Subscribe to the API client's waking/retry state (REQ-040-23). */
  subscribeSlow?: (cb: (state: SlowState) => void) => () => void;
  wait?: Sleep;
}

export function MiniApp(props: MiniAppProps) {
  return (
    <I18nextProvider i18n={props.i18n}>
      <Shell {...props} />
    </I18nextProvider>
  );
}

type Phase =
  | { kind: "booting" }
  | { kind: "gate" }
  | { kind: "retry" }
  | { kind: "ready" };

const BACK_SCREENS = new Set<Route["screen"]>(["notice", "profile", "fraud"]);
const FLASH_MS = 4_000;

function Shell({ port, api, search, i18n, subscribeSlow, wait = sleep }: MiniAppProps) {
  const { t } = useTranslation();
  const [phase, setPhase] = useState<Phase>({ kind: "booting" });
  const [bootCount, setBootCount] = useState(0);
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [me, setMe] = useState<MeResponse | null>(null);
  const [lang, setLang] = useState<Lang>("uz");
  const [stack, setStack] = useState<Route[]>([]);
  const [opportunities, setOpportunities] = useState<Opportunity[] | null>(null);
  const [notify, setNotify] = useState<NotifyStatus | null>(null);
  const [dataVersion, setDataVersion] = useState(0);
  const [flashKey, setFlashKey] = useState<string | null>(null);
  const [slow, setSlow] = useState<SlowState>("ok");
  /** Notice to open after onboarding (DT-040-6). */
  const pendingTarget = useRef<string | null>(null);

  useEffect(() => subscribeSlow?.(setSlow), [subscribeSlow]);

  // Theme from themeParams, repainted on themeChanged (REQ-040-6).
  useEffect(() => {
    if (!port) return;
    const paint = () => applyTheme(port.theme());
    paint();
    return port.onThemeChanged(paint);
  }, [port]);

  const switchLanguage = useCallback(
    (next: Lang) => {
      setLang(next);
      void i18n.changeLanguage(next);
    },
    [i18n],
  );

  // REQ-040-2: boot once, and again on retry.
  useEffect(() => {
    let alive = true;
    setPhase({ kind: "booting" });
    void boot(port, api, search).then((result) => {
      if (!alive) return;
      if (result.kind !== "ready") {
        setConfig(result.kind === "gate" ? result.config : null);
        setPhase({ kind: result.kind });
        return;
      }
      setConfig(result.config);
      setMe(result.me);
      switchLanguage(result.lang);
      const { route } = result;
      if (route.screen === "onboarding") {
        pendingTarget.current = route.then;
        setStack([{ screen: "onboarding" }]);
      } else if (route.screen === "notice") {
        setStack([{ screen: "home" }, { screen: "notice", noticeId: route.noticeId }]);
      } else {
        setStack([{ screen: "home" }]);
      }
      setPhase({ kind: "ready" });
    });
    return () => {
      alive = false;
    };
  }, [port, api, search, bootCount, switchLanguage]);

  // Flash messages disappear after a while.
  useEffect(() => {
    if (flashKey === null) return;
    const h = setTimeout(() => setFlashKey(null), FLASH_MS);
    return () => clearTimeout(h);
  }, [flashKey]);

  const top = stack[stack.length - 1];
  const canGoBack = stack.length > 1 && top !== undefined && BACK_SCREENS.has(top.screen);
  const back = useCallback(() => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s)), []);

  // REQ-040-7: Telegram BackButton on detail/profile/fraud, hidden on home.
  useEffect(() => {
    if (!port || phase.kind !== "ready") return;
    if (!canGoBack) {
      port.backButton.hide();
      return;
    }
    port.backButton.show();
    port.backButton.onClick(back);
    return () => port.backButton.offClick(back);
  }, [port, phase.kind, canGoBack, back]);

  const dropServerData = () => {
    setOpportunities(null);
    setDataVersion((v) => v + 1);
  };

  const actions: AppActions = {
    navigate: (route) => setStack((s) => [...s, route]),
    back,
    goHome: () => setStack([{ screen: "home" }]),
    fail: (err) => {
      if (isUnauthorized(err)) setPhase({ kind: "gate" }); // REQ-040-4
      else if (isProfileRequired(err)) setStack([{ screen: "onboarding" }]); // REQ-040-18
      else setFlashKey(errorKey(err));
    },
    flash: setFlashKey,
    setOpportunities,
    updateOpportunity: (next) => setOpportunities((list) => replaceOpportunity(list, next)),
    setNotify,
    saveProfile: async (input: ProfileInput, from): Promise<FieldErrors | null> => {
      if (!api || !port) return { form: "error.generic" };
      let next: MeResponse;
      try {
        next = await api.putProfile(input);
      } catch (err) {
        if (isUnauthorized(err)) {
          setPhase({ kind: "gate" });
          return null;
        }
        return profileErrorFields(err); // REQ-040-11
      }
      setMe(next);
      if (next.profile?.lang) switchLanguage(next.profile.lang);
      dropServerData(); // REQ-040-13
      if (from === "onboarding") {
        try {
          await askWriteAccessAfterOnboarding(port, api); // DT-040-30~32
        } catch (err) {
          if (isUnauthorized(err)) {
            setPhase({ kind: "gate" });
            return null;
          }
        }
        const target = pendingTarget.current;
        pendingTarget.current = null;
        setStack(
          target
            ? [{ screen: "home" }, { screen: "notice", noticeId: target }]
            : [{ screen: "home" }],
        ); // REQ-040-12
      } else {
        back();
      }
      return null;
    },
    changeLanguage: async (next: Lang) => {
      switchLanguage(next);
      // REQ-040-8: save at once when a profile exists, else it goes out with onboarding.
      if (!api || !me?.profile) return;
      try {
        const saved = await api.putProfile({ ...me.profile, lang: next });
        setMe(saved);
        dropServerData();
      } catch (err) {
        actions.fail(err);
      }
    },
  };

  const onRetry = () => {
    api?.resetSlow();
    if (phase.kind === "ready") dropServerData();
    else setBootCount((c) => c + 1);
  };

  const banner = (
    <ClockBanner demoDate={config?.demo_mode ? config.today : null} mock={port?.kind === "mock"} />
  );
  const slowBar =
    slow === "waking" ? (
      <p role="status" data-testid="waking" className="px-4 py-2 text-sm text-tg-hint">
        {t("common.waking")}
      </p>
    ) : slow === "retry" && phase.kind !== "retry" ? (
      <div className="px-4 py-2">
        <button type="button" data-testid="retry" onClick={onRetry} className="text-sm text-tg-link underline">
          {t("common.retry")}
        </button>
      </div>
    ) : null;

  if (phase.kind === "gate") {
    return (
      <>
        {banner}
        <Gate />
      </>
    );
  }
  if (phase.kind === "retry") {
    // DT-040-5: no business date, nothing but retry.
    return (
      <>
        {banner}
        <main className="p-4">
          <button type="button" data-testid="retry" onClick={onRetry} className="rounded-lg bg-tg-button px-4 py-2 text-tg-button-text">
            {t("common.retry")}
          </button>
        </main>
      </>
    );
  }
  if (phase.kind === "booting" || !config || !me || !api || !port || !top) {
    return (
      <>
        {banner}
        {slowBar}
      </>
    );
  }

  const state: AppState = { port, api, config, wait, me, lang, opportunities, notify, dataVersion };
  return (
    <AppContext.Provider value={{ ...state, ...actions }}>
      {banner}
      {slowBar}
      {port.kind === "mock" && canGoBack && (
        <button type="button" data-testid="mock-back" aria-label="back" onClick={back} className="px-4 pt-2 text-lg text-tg-link">
          ←
        </button>
      )}
      {flashKey && (
        <p role="alert" data-testid="flash" className="mx-4 mt-2 rounded bg-tg-secondary-bg p-2 text-sm">
          {t(flashKey)}
        </p>
      )}
      <Screen route={top} port={port} />
    </AppContext.Provider>
  );
}

function Screen({ route, port }: { route: Route; port: TelegramPort }) {
  switch (route.screen) {
    case "home":
      return <Opportunities />;
    case "notice":
      return <NoticeDetail key={route.noticeId} noticeId={route.noticeId} />;
    case "profile":
      return <Profile />;
    case "fraud":
      return <Fraud port={port} />;
    case "onboarding":
      return <Onboarding />;
  }
}

