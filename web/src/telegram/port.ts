/**
 * `TelegramPort` (040 §3.3): the only surface screen code uses to talk to Telegram.
 *
 * `window.Telegram` is read only inside `web/src/telegram/` (040 REQ-040-1). Two
 * implementations exist: `real.ts` (inside Telegram) and `mock.ts` (browser demo/dev,
 * bundled only when `VITE_ALLOW_MOCK_WEBAPP === "true"`).
 */

/** Subset of Telegram `ThemeParams` the app paints with (040 REQ-040-6). */
export interface ThemeParams {
  bg_color?: string;
  text_color?: string;
  hint_color?: string;
  link_color?: string;
  button_color?: string;
  button_text_color?: string;
  secondary_bg_color?: string;
  destructive_text_color?: string;
}

export interface Theme {
  params: ThemeParams;
  colorScheme: "light" | "dark";
}

/** `WebApp.downloadFile` params (Bot API 8.0). */
export interface DownloadFileParams {
  url: string;
  file_name: string;
}

export interface BackButtonPort {
  show(): void;
  hide(): void;
  onClick(cb: () => void): void;
  offClick(cb: () => void): void;
}

export interface TelegramPort {
  readonly kind: "real" | "mock";
  /** Value of the `Authorization` header (000 §3.3): `tma <initData>` or `mock <id>`. */
  authHeader(): string;
  /** Raw `language_code` hint for REQ-000-21 (not trusted for identity). */
  languageCode(): string | null;
  /** Telegram `start_param` (`startapp=`), or mock `?start=`. */
  startParam(): string | null;
  ready(): void;
  expand(): void;
  theme(): Theme;
  /** Returns an unsubscribe function. */
  onThemeChanged(cb: () => void): () => void;
  readonly backButton: BackButtonPort;
  openLink(url: string): void;
  openTelegramLink(url: string): void;
  isVersionAtLeast(version: string): boolean;
  /** Present only on `RealWebApp` (Bot API 8.0+ checked by the caller, DT-040-34). */
  readonly downloadFile?: (params: DownloadFileParams, cb?: (accepted: boolean) => void) => void;
  requestWriteAccess(cb: (allowed: boolean) => void): void;
}

/** CSS variable names used by `index.css` (`--tg-theme-*`). */
export const THEME_VARS: Record<keyof ThemeParams, string> = {
  bg_color: "--tg-theme-bg-color",
  text_color: "--tg-theme-text-color",
  hint_color: "--tg-theme-hint-color",
  link_color: "--tg-theme-link-color",
  button_color: "--tg-theme-button-color",
  button_text_color: "--tg-theme-button-text-color",
  secondary_bg_color: "--tg-theme-secondary-bg-color",
  destructive_text_color: "--tg-theme-destructive-text-color",
};

/** Light default palette (MockWebApp, and fallback for missing themeParams values). */
export const LIGHT_PALETTE: Required<ThemeParams> = {
  bg_color: "#ffffff",
  text_color: "#000000",
  hint_color: "#707579",
  link_color: "#2481cc",
  button_color: "#2481cc",
  button_text_color: "#ffffff",
  secondary_bg_color: "#f4f4f5",
  destructive_text_color: "#e53935",
};

const HEX_COLOR = /^#[0-9a-fA-F]{3,8}$/;

/**
 * Write theme colors to CSS variables. Missing or malformed values fall back to the
 * light palette for that variable only (040 §4).
 */
export function applyTheme(theme: Theme, root: HTMLElement = document.documentElement): void {
  for (const key of Object.keys(THEME_VARS) as (keyof ThemeParams)[]) {
    const value = theme.params[key];
    root.style.setProperty(THEME_VARS[key], value && HEX_COLOR.test(value) ? value : LIGHT_PALETTE[key]);
  }
  root.dataset.colorScheme = theme.colorScheme;
}

/** Open a source link: `https://t.me/` via `openTelegramLink`, else `openLink` (REQ-040-21). */
export function openSourceLink(port: TelegramPort, url: string): void {
  if (!isSafeLink(url)) return;
  if (url.startsWith("https://t.me/")) port.openTelegramLink(url);
  else port.openLink(url);
}

/** Links are drawn only when they start with `https://` (040 §4). */
export function isSafeLink(url: string | null | undefined): url is string {
  return typeof url === "string" && url.startsWith("https://");
}
