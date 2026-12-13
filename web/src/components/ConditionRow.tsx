import { useTranslation } from "react-i18next";
import { conditionRowView } from "../lib/display";
import { isSafeLink } from "../telegram/port";
import type { ConditionResult, OnList } from "../types/contracts";
import { Quote } from "./Quote";

export interface ConditionRowProps {
  condition: ConditionResult;
  /** `card` shows the row without self-report buttons (DT-040-26). */
  variant: "card" | "detail";
  /** Current `Opportunity.on_list` (detail only). */
  onList?: OnList | null;
  /** `closed` notices hide the self-report buttons (DT-040-26). */
  closed?: boolean;
  selfReportBusy?: boolean;
  onSelfReport?(value: OnList | null): void;
  onOpenProfile?(): void;
  sourceUrl?: string;
  onOpenSource?(url: string): void;
}

const SELF_REPORT: { value: OnList | null; key: string }[] = [
  { value: "yes", key: "selfreport.yes" },
  { value: "no", key: "selfreport.no" },
  { value: null, key: "selfreport.unknown" },
];

/** DT-040-20~29: one `ConditionResult`. */
export function ConditionRow(props: ConditionRowProps) {
  const { t } = useTranslation();
  const { condition } = props;
  const view = conditionRowView(condition);
  if (view.hidden) return null;

  // Industry codes and self-report values are shown translated (040 §2.2).
  const showValue = (value: string) => {
    if (value === "-") return value;
    if (condition.type === "industry") {
      return value
        .split(",")
        .map((code) => t(`industry.${code.trim()}`, { defaultValue: code.trim() }))
        .join(", ");
    }
    if (condition.type === "on_list") return t(`selfreport.${value}`, { defaultValue: value });
    return value;
  };

  return (
    <li data-testid="condition-row" data-condition={condition.condition_id} className="py-2">
      <div className="flex gap-2">
        <span data-testid="condition-icon" aria-hidden="true" className="w-4 shrink-0 text-center">
          {view.icon}
        </span>
        <div className="min-w-0 flex-1">
          {view.labelKey && <div className="text-sm font-medium">{t(view.labelKey)}</div>}
          {view.values && (
            <div data-testid="cond-row" className="text-sm">
              {t("cond.row", {
                threshold: showValue(view.values.threshold),
                user_value: showValue(view.values.userValue),
              })}
            </div>
          )}
          {view.addField && (
            <div className="text-sm text-tg-hint">
              {t("hint.add_field", { field: t(view.addField) })}{" "}
              {props.onOpenProfile && (
                <button type="button" className="text-tg-link underline" onClick={props.onOpenProfile}>
                  {t("nav.profile")}
                </button>
              )}
            </div>
          )}
          {view.inferred && (
            <div data-testid="hint-inferred" className="text-xs text-tg-hint">
              {t("hint.inferred")}
            </div>
          )}
          <Quote text={view.evidenceQuote} />
          {view.sourceLink && props.sourceUrl && isSafeLink(props.sourceUrl) && props.onOpenSource && (
            <button
              type="button"
              className="mt-1 text-xs text-tg-link underline"
              onClick={() => props.onOpenSource!(props.sourceUrl!)}
            >
              {t("common.source_link")}
            </button>
          )}
          {view.selfReport && props.variant === "detail" && !props.closed && props.onSelfReport && (
            <div role="group" aria-label={t("selfreport.question")} className="mt-2 flex gap-2">
              {SELF_REPORT.map(({ value, key }) => {
                const active = (props.onList ?? null) === value;
                return (
                  <button
                    key={key}
                    type="button"
                    data-testid={`selfreport-${value ?? "unknown"}`}
                    aria-pressed={active}
                    disabled={props.selfReportBusy}
                    onClick={() => props.onSelfReport!(value)}
                    className={
                      "rounded px-3 py-1 text-sm disabled:opacity-50 " +
                      (active ? "bg-tg-button text-tg-button-text" : "bg-tg-secondary-bg")
                    }
                  >
                    {t(key)}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </li>
  );
}
