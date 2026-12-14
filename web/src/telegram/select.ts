/** Wrapper choice (040 DT-040-1~4). The only place that reads `window.Telegram`. */
import type { TelegramPort } from "./port";
import { createRealPort, type WebAppLike } from "./real";

export type WrapperKind = "real" | "mock" | "none";

/**
 * DT-040-1~3. "Inside Telegram" = `WebApp.initData` is a non-empty string; a script
 * that failed to load counts as outside.
 */
export function decideWrapper(insideTelegram: boolean, allowMock: boolean): WrapperKind {
  if (insideTelegram) return "real"; // DT-040-1
  if (allowMock) return "mock"; // DT-040-2 (DT-040-4 is decided later by the server's 401)
  return "none"; // DT-040-3
}

/** `window.Telegram.WebApp` if the page runs inside Telegram, else `null`. */
export function telegramWebApp(win: unknown = typeof window === "undefined" ? undefined : window): WebAppLike | null {
  const webApp = (win as { Telegram?: { WebApp?: Partial<WebAppLike> } } | undefined)?.Telegram?.WebApp;
  if (!webApp || typeof webApp.initData !== "string" || webApp.initData === "") return null;
  return webApp as WebAppLike;
}

export interface SelectOptions {
  webApp: WebAppLike | null;
  allowMock: boolean;
  /** Loads `MockWebApp` lazily so it stays out of non-mock bundles (040 §3.3). */
  loadMock: () => Promise<TelegramPort>;
}

export async function selectPort(opts: SelectOptions): Promise<TelegramPort | null> {
  switch (decideWrapper(opts.webApp !== null, opts.allowMock)) {
    case "real":
      return createRealPort(opts.webApp!);
    case "mock":
      return opts.loadMock();
    case "none":
      return null;
  }
}

/** Build flag `VITE_ALLOW_MOCK_WEBAPP` (string `"true"` only). */
export const ALLOW_MOCK_WEBAPP = import.meta.env.VITE_ALLOW_MOCK_WEBAPP === "true";

/** Runtime entry: pick the wrapper for this page load. */
export function selectBrowserPort(): Promise<TelegramPort | null> {
  return selectPort({
    webApp: telegramWebApp(),
    allowMock: ALLOW_MOCK_WEBAPP,
    // The literal env comparison lets Vite drop `./mock` when the flag is off.
    loadMock: () =>
      import.meta.env.VITE_ALLOW_MOCK_WEBAPP === "true"
        ? import("./mock").then((m) => m.createMockPort(m.browserMockEnv()))
        : Promise.reject(new Error("MockWebApp is not in this build")),
  });
}
