import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import ko from "./ko.json";
import ru from "./ru.json";
import uz from "./uz.json";

/** UI languages in `ConfigResponse.languages` order (000 §3.4). */
export const UI_LANGUAGES = ["uz", "ru", "ko", "en"] as const;

/**
 * Initialise react-i18next. Missing or empty values fall back to uz, then ko, then the
 * key name (000 REQ-000-22). Keys and translations are filled in by T-15 (040 §3.4).
 */
export function initI18n(lng: string = "uz") {
  if (i18n.isInitialized) return i18n;
  void i18n.use(initReactI18next).init({
    resources: {
      uz: { translation: uz },
      ru: { translation: ru },
      ko: { translation: ko },
      en: { translation: en },
    },
    lng,
    fallbackLng: ["uz", "ko"],
    returnEmptyString: false,
    interpolation: { escapeValue: false },
  });
  return i18n;
}
