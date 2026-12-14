import { useTranslation } from "react-i18next";

export interface ClockBannerProps {
  /** `ConfigResponse.today` when `demo_mode` is on, else `null` (REQ-040-22). */
  demoDate: string | null;
  /** `MockWebApp` in use: show the `[MOCK]` token. */
  mock: boolean;
}

/** Top-of-screen demo markers (REQ-040-22, REQ-000-5, constitution 5). */
export function ClockBanner({ demoDate, mock }: ClockBannerProps) {
  const { t } = useTranslation();
  if (demoDate === null && !mock) return null;
  return (
    <div
      role="status"
      data-testid="clock-banner"
      className="sticky top-0 z-10 flex gap-2 bg-tg-secondary-bg px-4 py-1 text-xs text-tg-hint"
    >
      {mock && <span data-testid="mock-token">[MOCK]</span>}
      {demoDate !== null && <span>{t("demo.clock_banner", { date: demoDate })}</span>}
    </div>
  );
}
