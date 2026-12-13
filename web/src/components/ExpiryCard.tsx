import { useTranslation } from "react-i18next";
import { dayToken } from "../lib/display";
import type { ExpiryInfo } from "../types/contracts";

/** REQ-040-14: expiry month (or exact date) and server `days_to_expiry`. */
export function ExpiryCard({ expiry }: { expiry: ExpiryInfo }) {
  const { t } = useTranslation();
  return (
    <section data-testid="expiry-card" className="rounded-lg bg-tg-secondary-bg p-3">
      <div className="text-sm text-tg-hint">{t("label.expiry")}</div>
      <div className="flex items-baseline gap-3">
        <span data-testid="expiry-value" className="text-xl font-semibold">
          {expiry.exact ? expiry.expiry_earliest : expiry.expiry_month}
        </span>
        <span data-testid="expiry-day" className="font-mono">
          {dayToken(expiry.days_to_expiry)}
        </span>
      </div>
    </section>
  );
}
