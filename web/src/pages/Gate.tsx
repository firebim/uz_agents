import { useTranslation } from "react-i18next";

/** DT-040-3·4, REQ-040-4: the only thing shown outside Telegram or after a 401. */
export function Gate() {
  const { t } = useTranslation();
  return (
    <main data-testid="gate" className="p-4">
      <p className="text-tg-hint">{t("gate.open_in_telegram")}</p>
    </main>
  );
}
