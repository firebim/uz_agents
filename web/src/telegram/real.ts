/** `RealWebApp`: thin wrapper over the official `telegram-web-app.js` object (040 §3.3). */
import type { DownloadFileParams, TelegramPort, Theme, ThemeParams } from "./port";

/** The part of `window.Telegram.WebApp` the wrapper touches. */
export interface WebAppLike {
  initData: string;
  initDataUnsafe?: { user?: { language_code?: string }; start_param?: string };
  version?: string;
  themeParams?: ThemeParams;
  colorScheme?: "light" | "dark";
  ready(): void;
  expand(): void;
  onEvent(event: "themeChanged", cb: () => void): void;
  offEvent(event: "themeChanged", cb: () => void): void;
  BackButton: {
    show(): void;
    hide(): void;
    onClick(cb: () => void): void;
    offClick(cb: () => void): void;
  };
  openLink(url: string): void;
  openTelegramLink(url: string): void;
  isVersionAtLeast(version: string): boolean;
  downloadFile?: (params: DownloadFileParams, cb?: (accepted: boolean) => void) => void;
  requestWriteAccess?: (cb?: (allowed: boolean) => void) => void;
}

export function createRealPort(webApp: WebAppLike): TelegramPort {
  // Version guard: calling an API newer than the client throws in telegram-web-app.js.
  const atLeast = (v: string): boolean => {
    try {
      return webApp.isVersionAtLeast(v);
    } catch {
      return false;
    }
  };
  const downloadFile =
    typeof webApp.downloadFile === "function"
      ? (params: DownloadFileParams, cb?: (accepted: boolean) => void) =>
          webApp.downloadFile!(params, cb)
      : undefined;

  return {
    kind: "real",
    authHeader: () => `tma ${webApp.initData}`,
    languageCode: () => webApp.initDataUnsafe?.user?.language_code ?? null,
    startParam: () => webApp.initDataUnsafe?.start_param ?? null,
    ready: () => webApp.ready(),
    expand: () => webApp.expand(),
    theme: (): Theme => ({
      params: webApp.themeParams ?? {},
      colorScheme: webApp.colorScheme === "dark" ? "dark" : "light",
    }),
    onThemeChanged: (cb) => {
      webApp.onEvent("themeChanged", cb);
      return () => webApp.offEvent("themeChanged", cb);
    },
    backButton: {
      show: () => webApp.BackButton.show(),
      hide: () => webApp.BackButton.hide(),
      onClick: (cb) => webApp.BackButton.onClick(cb),
      offClick: (cb) => webApp.BackButton.offClick(cb),
    },
    openLink: (url) => webApp.openLink(url),
    openTelegramLink: (url) => webApp.openTelegramLink(url),
    isVersionAtLeast: atLeast,
    downloadFile,
    requestWriteAccess: (cb) => {
      if (!atLeast("6.9") || typeof webApp.requestWriteAccess !== "function") {
        cb(false);
        return;
      }
      webApp.requestWriteAccess((allowed) => cb(allowed === true));
    },
  };
}
