import i18n, { type i18n as I18n } from "i18next";
import { initReactI18next } from "react-i18next";
import type { Lang } from "../types/contracts";
import en from "./en.json";
import ko from "./ko.json";
import ru from "./ru.json";
import uz from "./uz.json";

/** UI languages in `ConfigResponse.languages` order (000 §3.4). */
export const UI_LANGUAGES = ["uz", "ru", "ko", "en"] as const satisfies readonly Lang[];

/** Language names are language-neutral tokens, written in their own language (040 §1.1). */
export const LANGUAGE_NAMES: Record<Lang, string> = {
  uz: "O‘zbekcha",
  ru: "Русский",
  ko: "한국어",
  en: "English",
};

export const RESOURCES = {
  uz: { translation: uz },
  ru: { translation: ru },
  ko: { translation: ko },
  en: { translation: en },
} as const;

/** Prefix of the admin screen keys (050 §3.5), kept out of the user key budget. */
export const ADMIN_PREFIX = "admin.";

/**
 * The 43 user mini-app keys of 040 §3.4 (000 REQ-000-23 caps this set at 50).
 * `ErrorResponse.message_key` is shown only if it is one of these (040 §3.1).
 * The `admin.*` keys of 050 are not user keys (050 REQ-050-15).
 */
export const UI_KEYS: readonly string[] = leafKeys(ko).filter((k) => !k.startsWith(ADMIN_PREFIX));

/** The six admin screen keys of 050 §3.5. */
export const ADMIN_KEYS: readonly string[] = leafKeys(ko).filter((k) => k.startsWith(ADMIN_PREFIX));

export function leafKeys(tree: object, prefix = ""): string[] {
  return Object.entries(tree).flatMap(([k, v]) =>
    v !== null && typeof v === "object" ? leafKeys(v as object, `${prefix}${k}.`) : [`${prefix}${k}`],
  );
}

export function isUiKey(key: string | null | undefined): key is string {
  return typeof key === "string" && UI_KEYS.includes(key);
}

/** REQ-000-21: `language_code` before `-`, lower-cased, if supported; else `uz`. */
export function pickLanguage(languageCode: string | null | undefined): Lang {
  const base = (languageCode ?? "").split("-")[0]!.toLowerCase();
  return (UI_LANGUAGES as readonly string[]).includes(base) ? (base as Lang) : "uz";
}

type Resources = Record<Lang, { translation: object }>;

const options = (lng: Lang, resources: Resources = RESOURCES) => ({
  resources,
  lng,
  fallbackLng: ["uz", "ko"],
  returnEmptyString: false,
  returnNull: false,
  initAsync: false,
  interpolation: { escapeValue: false, prefix: "{", suffix: "}" },
});

/**
 * Create an i18next instance (tests use one per render). Missing or empty values fall
 * back to uz, then ko, then the key name (000 REQ-000-22). Placeholders use `{name}`.
 */
export function createI18n(lng: Lang = "uz", resources?: Resources): I18n {
  const instance = i18n.createInstance();
  void instance.use(initReactI18next).init(options(lng, resources));
  return instance;
}

/** App-wide instance (used by `main.tsx`). */
export function initI18n(lng: Lang = "uz"): I18n {
  if (!i18n.isInitialized) void i18n.use(initReactI18next).init(options(lng));
  return i18n;
}
