/**
 * `MockWebApp` (040 §3.3, DT-040-2): browser demo/dev stand-in for Telegram.
 *
 * Imported only through the dynamic import in `select.ts`, which Vite drops from the
 * bundle unless `VITE_ALLOW_MOCK_WEBAPP === "true"`. The server still refuses `mock`
 * auth in production (000 DT-000-7), so this never grants identity on its own.
 */
import { LIGHT_PALETTE, type TelegramPort } from "./port";

export interface MockEnv {
  /** `location.search` of the page. */
  search: string;
  /** `navigator.language`. */
  language: string | null;
  open(url: string): void;
}

const POSITIVE_INT = /^[1-9][0-9]{0,14}$/;

/** `?mock_user=` positive integer, otherwise `1` (DT-040-2). */
export function mockUserId(search: string): number {
  const raw = new URLSearchParams(search).get("mock_user");
  return raw !== null && POSITIVE_INT.test(raw) ? Number(raw) : 1;
}

export function createMockPort(env: MockEnv): TelegramPort {
  const id = mockUserId(env.search);
  const start = new URLSearchParams(env.search).get("start");
  return {
    kind: "mock",
    authHeader: () => `mock ${id}`,
    languageCode: () => env.language,
    startParam: () => (start === null || start === "" ? null : start),
    ready: () => {},
    expand: () => {},
    theme: () => ({ params: { ...LIGHT_PALETTE }, colorScheme: "light" }),
    onThemeChanged: () => () => {},
    // The screen draws its own '←' button for mock (REQ-040-7).
    backButton: { show: () => {}, hide: () => {}, onClick: () => {}, offClick: () => {} },
    openLink: (url) => env.open(url),
    openTelegramLink: (url) => env.open(url),
    isVersionAtLeast: () => false,
    requestWriteAccess: (cb) => cb(true),
  };
}

/** Real-browser env for `createMockPort`. */
export function browserMockEnv(): MockEnv {
  return {
    search: window.location.search,
    language: typeof navigator !== "undefined" ? navigator.language : null,
    open: (url) => {
      window.open(url, "_blank", "noopener");
    },
  };
}
