/**
 * Display rules for cards, detail and condition rows (040 DT-040-10~29, 000 DT-000-12~15).
 *
 * Pure view-models: they only re-shape server values. They never judge eligibility or
 * compute dates (constitution 1·6, 040 REQ-040-5).
 */
import type {
  ConditionResult,
  ConditionType,
  Eligibility,
  NoticeBrief,
  Opportunity,
  SourceKind,
} from "../types/contracts";
import { formatSnapshotAt } from "./clock";

/** `D-day` / `D-n` / `D+n` from a server day count; `null` → nothing (040 §2.2). */
export function dayToken(days: number | null | undefined): string | null {
  if (days === null || days === undefined) return null;
  if (days === 0) return "D-day";
  return days > 0 ? `D-${days}` : `D+${-days}`;
}

/** DT-000-12~15 source label: `live` none, `snapshot` `[CACHED] <time>`, demo `[DEMO]`. */
export function sourceLabel(kind: SourceKind, snapshotAt: string | null): string | null {
  switch (kind) {
    case "live":
      return null;
    case "snapshot":
      return snapshotAt ? `[CACHED] ${formatSnapshotAt(snapshotAt)}` : "[CACHED]";
    case "demo_fixture":
      return "[DEMO]";
  }
}

export type Icon = "✓" | "✗" | "?";

export interface BadgeView {
  icon: Icon;
  statusKey: "status.eligible" | "status.not_eligible" | "status.needs_check";
  /** DT-040-13: `already_selected` adds `profile.selected` next to the badge. */
  selected: boolean;
  /** Calendar button allowed by the badge row (still needs `calendar_url`). */
  calendarAllowed: boolean;
}

/** DT-040-10~13. */
export function badgeView(eligibility: Pick<Eligibility, "status" | "codes">): BadgeView {
  switch (eligibility.status) {
    case "eligible":
      return { icon: "✓", statusKey: "status.eligible", selected: false, calendarAllowed: true };
    case "needs_check":
      return { icon: "?", statusKey: "status.needs_check", selected: false, calendarAllowed: true };
    case "not_eligible":
      return {
        icon: "✗",
        statusKey: "status.not_eligible",
        selected: eligibility.codes.includes("already_selected"),
        calendarAllowed: false,
      };
  }
}

export type DatePart =
  | { key: "notice.deadline"; date: string; day: string | null }
  | { key: "notice.upcoming"; date: string }
  | { key: "notice.closed" };

/** DT-040-14~18. Returns the parts of the date line in order (empty = no line). */
export function dateLine(
  notice: Pick<NoticeBrief, "phase" | "open_on" | "deadline" | "days_left">,
): DatePart[] {
  const deadline = (date: string): DatePart => ({
    key: "notice.deadline",
    date,
    day: dayToken(notice.days_left),
  });
  switch (notice.phase) {
    case "closed":
      return [{ key: "notice.closed" }]; // DT-040-18
    case "open":
      return notice.deadline ? [deadline(notice.deadline)] : []; // DT-040-14, 17
    case "upcoming": {
      const parts: DatePart[] = [];
      if (notice.open_on) parts.push({ key: "notice.upcoming", date: notice.open_on }); // DT-040-15·16
      if (notice.deadline) parts.push(deadline(notice.deadline));
      return parts;
    }
  }
}

/** Condition names by type (040 §2.2 '조건 줄'). `other` has no name. */
export const CONDITION_LABEL: Record<ConditionType, string | null> = {
  validity_after: "label.expiry",
  expiring_within_months: "label.expiry",
  birth_year_range: "profile.birth_year",
  min_score: "profile.score",
  industry: "profile.industry",
  on_list: "selfreport.question",
  // 040 §2.2 writes `profile.registered`, which is not one of the 43 keys of §3.4;
  // the registration field key `profile.registered_ym` is used instead.
  registration_pending: "profile.registered_ym",
  other: null,
};

export interface ConditionRowView {
  /** DT-040-29: `already_selected` is shown on the badge, not as a row. */
  hidden: boolean;
  icon: Icon;
  labelKey: string | null;
  /** `cond.row` values (missing side = `-`), or `null` when the row is omitted. */
  values: { threshold: string; userValue: string } | null;
  /** `hint.add_field` with this field key, plus an "open profile" action. */
  addField: string | null;
  /** DT-040-26: self-report buttons (detail only, hidden when closed). */
  selfReport: boolean;
  /** DT-040-27: source link under the quote. */
  sourceLink: boolean;
  /** DT-040-28. */
  inferred: boolean;
  evidenceQuote: string;
}

const ADD_FIELD: Record<string, string> = {
  validity_boundary_month: "profile.expiry_exact", // DT-040-22
  expiry_window_boundary_month: "profile.expiry_exact", // DT-040-22
  birth_year_missing: "profile.birth_year", // DT-040-23
  score_missing: "profile.score", // DT-040-24
};

const ICON: Record<ConditionResult["result"], Icon> = { pass: "✓", fail: "✗", unknown: "?" };

/** DT-040-20~29. Rows 22~27·29 take precedence over 20·21; 28 is added on top. */
export function conditionRowView(c: ConditionResult): ConditionRowView {
  const hasValue = c.threshold !== null || c.user_value !== null;
  const values = hasValue ? { threshold: c.threshold ?? "-", userValue: c.user_value ?? "-" } : null;
  const base: ConditionRowView = {
    hidden: false,
    icon: ICON[c.result],
    labelKey: CONDITION_LABEL[c.type] ?? null,
    values,
    addField: null,
    selfReport: false,
    sourceLink: false,
    inferred: c.inferred,
    evidenceQuote: c.evidence_quote,
  };

  if (c.code === "already_selected") return { ...base, hidden: true }; // DT-040-29
  if (c.type === "on_list") return { ...base, values: null, selfReport: true }; // DT-040-26
  if (c.type === "other" || (c.result === "unknown" && c.code === "unsupported_condition")) {
    return { ...base, values: null, sourceLink: true }; // DT-040-27
  }
  if (c.result === "unknown" && c.code !== null) {
    if (c.code === "validity_boundary_month" || c.code === "expiry_window_boundary_month") {
      return { ...base, addField: ADD_FIELD[c.code]! }; // DT-040-22: cond.row + hint
    }
    if (c.code === "birth_year_missing" || c.code === "score_missing") {
      return { ...base, values: null, addField: ADD_FIELD[c.code]! }; // DT-040-23·24
    }
    if (c.code === "birth_boundary_year") return base; // DT-040-25: cond.row only
  }
  // DT-040-20 (pass: values only when present), DT-040-21 (fail: cond.row), unknown codes.
  return base;
}

/**
 * The one condition row a card shows (REQ-040-15, [Q4]): none when `eligible`; else the
 * condition of the first code in `codes`. When that row has no threshold (e.g.
 * `already_registered`) and a later code's row has one, the later row is used so the
 * card shows a concrete "required vs. mine" line (AC-040-1).
 */
export function cardCondition(opportunity: Opportunity): ConditionResult | null {
  const { status, codes, conditions } = opportunity.eligibility;
  if (status === "eligible") return null;
  const byCode = codes
    .map((code) => conditions.find((c) => c.code === code))
    .filter((c): c is ConditionResult => c !== undefined);
  const first = byCode[0];
  if (!first) return null;
  if (first.threshold !== null) return first;
  return byCode.find((c) => c.threshold !== null) ?? first;
}
