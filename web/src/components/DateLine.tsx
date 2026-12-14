import { useTranslation } from "react-i18next";
import { dateLine } from "../lib/display";
import type { NoticeBrief } from "../types/contracts";

/** DT-040-14~18. Dates and `D` tokens come from the server as-is (REQ-040-5). */
export function DateLine({ notice }: { notice: Pick<NoticeBrief, "phase" | "open_on" | "deadline" | "days_left"> }) {
  const { t } = useTranslation();
  const parts = dateLine(notice);
  if (parts.length === 0) return null;
  return (
    <div data-testid="date-line" className="flex flex-wrap gap-x-3 text-sm">
      {parts.map((p) => (
        <span key={p.key}>
          {p.key === "notice.closed" ? t(p.key) : t(p.key, { date: p.date })}
          {p.key === "notice.deadline" && p.day && <span className="ml-1 font-mono">{p.day}</span>}
        </span>
      ))}
    </div>
  );
}
