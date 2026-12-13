import { useTranslation } from "react-i18next";
import { FRAUD } from "../content/fraud";
import { Quote } from "../components/Quote";
import { openSourceLink, type TelegramPort } from "../telegram/port";

/**
 * Fraud response (REQ-040-24): constants and `fraud.body` only. No input, no request,
 * no analytics: links open through the Telegram wrapper and nothing is reported.
 */
export function Fraud({ port }: { port: TelegramPort }) {
  const { t } = useTranslation();
  const open = (url: string) => openSourceLink(port, url);
  const link = (url: string, label: string) => (
    <button type="button" className="break-all text-left text-tg-link underline" onClick={() => open(url)}>
      {label}
    </button>
  );
  return (
    <main data-testid="fraud" className="flex flex-col gap-3 p-4">
      <h1 className="font-semibold">{t("fraud.entry")}</h1>
      <p>{t("fraud.body")}</p>
      <section>
        {FRAUD.quotes.map((q) => (
          <Quote key={q} text={q} />
        ))}
        <div className="mt-1 text-xs">{link(FRAUD.sourceUrl, FRAUD.sourceUrl.replace("https://", ""))}</div>
      </section>
      <ul className="flex flex-col gap-2 text-sm">
        <li>{link(FRAUD.anticorruption.telegramUrl, FRAUD.anticorruption.telegramHandle)}</li>
        <li>
          <a className="text-tg-link underline" href={`mailto:${FRAUD.anticorruption.email}`}>
            {FRAUD.anticorruption.email}
          </a>
        </li>
        <li>
          <a className="font-mono text-tg-link underline" href={`tel:${FRAUD.callCenter.number}`}>
            {FRAUD.callCenter.number}
          </a>{" "}
          <span className="text-tg-hint">{FRAUD.callCenter.hours}</span>{" "}
          {link(FRAUD.callCenter.contactsUrl, FRAUD.callCenter.contactsUrl.replace("https://", ""))}
        </li>
        <li>{link(FRAUD.licensedAgenciesUrl, FRAUD.licensedAgenciesUrl.replace("https://", ""))}</li>
      </ul>
    </main>
  );
}
