import { useTranslation } from "react-i18next";

/** Placeholder shell. Screens, the Telegram wrapper and API calls come in T-15. */
export default function App() {
  const { t } = useTranslation();
  return (
    <main className="min-h-screen bg-tg-bg p-4 text-tg-text">
      <p className="text-tg-hint">{t("gate.open_in_telegram")}</p>
    </main>
  );
}
