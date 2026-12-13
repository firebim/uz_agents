import { useTranslation } from "react-i18next";
import { badgeView } from "../lib/display";
import type { Eligibility } from "../types/contracts";

/** DT-040-10~13: icon + text, never color alone (REQ-040-6). */
export function StatusBadge({ eligibility }: { eligibility: Pick<Eligibility, "status" | "codes"> }) {
  const { t } = useTranslation();
  const view = badgeView(eligibility);
  return (
    <div data-testid="badge" data-status={eligibility.status} className="flex flex-wrap items-center gap-2 text-sm font-medium">
      <span aria-hidden="true">{view.icon}</span>
      <span>{t(view.statusKey)}</span>
      {view.selected && <span className="text-tg-hint">{t("profile.selected")}</span>}
    </div>
  );
}
