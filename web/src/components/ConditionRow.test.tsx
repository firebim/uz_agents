import { I18nextProvider } from "react-i18next";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createI18n } from "../i18n";
import { conditionRowView } from "../lib/display";
import { allByTestId, byTestId, click, mount, type Mounted } from "../test/harness";
import { cond } from "../test/fixtures";
import type { ConditionResult } from "../types/contracts";
import { ConditionRow, type ConditionRowProps } from "./ConditionRow";

const i18n = createI18n("ko");
const t = i18n.t.bind(i18n);
let mounted: Mounted | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

async function renderRow(c: ConditionResult, props: Partial<ConditionRowProps> = {}) {
  mounted = await mount(
    <I18nextProvider i18n={i18n}>
      <ul>
        <ConditionRow condition={c} variant="detail" {...props} />
      </ul>
    </I18nextProvider>,
  );
  return mounted.container;
}

const icon = (root: ParentNode) => byTestId(root, "condition-icon")!.textContent;
const quote = (root: ParentNode) => root.querySelector("blockquote")!.textContent;

describe("DT-040-20..29 condition row", () => {
  it("DT-040-20 pass: ✓, cond.row only when values exist, always the quote", async () => {
    const c = await renderRow(cond({ type: "min_score", evidence_quote: "80 points or higher" }));
    expect(icon(c)).toBe("✓");
    expect(c.textContent).toContain(t("profile.score"));
    expect(byTestId(c, "cond-row")).toBeNull();
    expect(quote(c)).toBe("80 points or higher");
    mounted!.unmount();
    const c2 = await renderRow(cond({ type: "min_score", threshold: "80", user_value: "85" }));
    expect(byTestId(c2, "cond-row")!.textContent).toBe(t("cond.row", { threshold: "80", user_value: "85" }));
  });

  it("DT-040-21 fail with any code: ✗ + cond.row (missing side shown as -)", async () => {
    const c = await renderRow(
      cond({ type: "registration_pending", result: "fail", code: "already_registered", user_value: "2025-02" }),
    );
    expect(icon(c)).toBe("✗");
    expect(c.textContent).toContain(t("profile.registered_ym"));
    expect(byTestId(c, "cond-row")!.textContent).toBe(t("cond.row", { threshold: "-", user_value: "2025-02" }));
  });

  it("DT-040-21 industry codes are translated in cond.row", async () => {
    const c = await renderRow(
      cond({ type: "industry", result: "fail", code: "industry_mismatch", threshold: "manufacturing,construction", user_value: "service" }),
    );
    expect(byTestId(c, "cond-row")!.textContent).toBe(
      t("cond.row", {
        threshold: `${t("industry.manufacturing")}, ${t("industry.construction")}`,
        user_value: t("industry.service"),
      }),
    );
  });

  it("DT-040-22 boundary month: ? + cond.row + hint.add_field(profile.expiry_exact) + open profile", async () => {
    const onOpenProfile = vi.fn();
    for (const code of ["validity_boundary_month", "expiry_window_boundary_month"]) {
      const c = await renderRow(
        cond({ type: "validity_after", result: "unknown", code, threshold: "2027-08-05", user_value: "2027-08-01~2027-08-31" }),
        { onOpenProfile },
      );
      expect(icon(c)).toBe("?");
      expect(c.textContent).toContain(t("label.expiry"));
      expect(byTestId(c, "cond-row")).not.toBeNull();
      expect(c.textContent).toContain(t("hint.add_field", { field: t("profile.expiry_exact") }));
      await click(Array.from(c.querySelectorAll("button")).find((b) => b.textContent === t("nav.profile"))!);
      mounted!.unmount();
    }
    expect(onOpenProfile).toHaveBeenCalledTimes(2);
  });

  it("DT-040-23 birth_year_missing: ? + hint.add_field(profile.birth_year), no cond.row", async () => {
    const c = await renderRow(
      cond({ type: "birth_year_range", result: "unknown", code: "birth_year_missing", threshold: "1992-01-02~2006-12-31" }),
      { onOpenProfile: vi.fn() },
    );
    expect(icon(c)).toBe("?");
    expect(byTestId(c, "cond-row")).toBeNull();
    expect(c.textContent).toContain(t("hint.add_field", { field: t("profile.birth_year") }));
  });

  it("DT-040-24 score_missing: ? + hint.add_field(profile.score)", async () => {
    const c = await renderRow(cond({ type: "min_score", result: "unknown", code: "score_missing", threshold: "80" }), {
      onOpenProfile: vi.fn(),
    });
    expect(icon(c)).toBe("?");
    expect(byTestId(c, "cond-row")).toBeNull();
    expect(c.textContent).toContain(t("hint.add_field", { field: t("profile.score") }));
  });

  it("DT-040-25 birth_boundary_year: ? + cond.row only (no hint)", async () => {
    const c = await renderRow(
      cond({ type: "birth_year_range", result: "unknown", code: "birth_boundary_year", threshold: "1992-01-02~", user_value: "1992" }),
    );
    expect(icon(c)).toBe("?");
    expect(byTestId(c, "cond-row")!.textContent).toBe(t("cond.row", { threshold: "1992-01-02~", user_value: "1992" }));
    expect(conditionRowView(cond({ result: "unknown", code: "birth_boundary_year", type: "birth_year_range" })).addField).toBeNull();
  });

  it("DT-040-26 on_list: no cond.row, three self-report buttons with the current value (detail only, not when closed)", async () => {
    const onSelfReport = vi.fn();
    const onList = cond({ type: "on_list", result: "fail", code: "on_list_no", user_value: "no" });
    const c = await renderRow(onList, { onList: "no", onSelfReport });
    expect(icon(c)).toBe("✗");
    expect(byTestId(c, "cond-row")).toBeNull();
    expect(c.textContent).toContain(t("selfreport.question"));
    expect(byTestId(c, "selfreport-no")!.getAttribute("aria-pressed")).toBe("true");
    expect(byTestId(c, "selfreport-yes")!.getAttribute("aria-pressed")).toBe("false");
    await click(byTestId(c, "selfreport-yes"));
    await click(byTestId(c, "selfreport-unknown"));
    expect(onSelfReport.mock.calls).toEqual([["yes"], [null]]);
    mounted!.unmount();
    const busy = await renderRow(onList, { onList: "no", onSelfReport, selfReportBusy: true });
    expect(allByTestId(busy, "selfreport-yes")[0]!.hasAttribute("disabled")).toBe(true);
    mounted!.unmount();
    const closed = await renderRow(onList, { onList: "no", onSelfReport, closed: true });
    expect(byTestId(closed, "selfreport-yes")).toBeNull();
    mounted!.unmount();
    const card = await renderRow(onList, { variant: "card", onSelfReport });
    expect(byTestId(card, "selfreport-yes")).toBeNull();
  });

  it("DT-040-27 unsupported_condition / type other: ? + quote + source link, no cond.row or name", async () => {
    const onOpenSource = vi.fn();
    const c = await renderRow(
      cond({ type: "other", result: "unknown", code: "unsupported_condition", evidence_quote: "TOPIK certificate" }),
      { sourceUrl: "https://gov.uz/en/migration/news/view/229236", onOpenSource },
    );
    expect(icon(c)).toBe("?");
    expect(byTestId(c, "cond-row")).toBeNull();
    expect(quote(c)).toBe("TOPIK certificate");
    await click(Array.from(c.querySelectorAll("button")).find((b) => b.textContent === t("common.source_link"))!);
    expect(onOpenSource).toHaveBeenCalledWith("https://gov.uz/en/migration/news/view/229236");
    expect(conditionRowView(cond({ type: "min_score", result: "unknown", code: "unsupported_condition", threshold: "80" })).values).toBeNull();
  });

  it("DT-040-28 inferred=true adds hint.inferred on top of the result row", async () => {
    const c = await renderRow(cond({ type: "expiring_within_months", inferred: true }));
    expect(icon(c)).toBe("✓");
    expect(byTestId(c, "hint-inferred")!.textContent).toBe(t("hint.inferred"));
  });

  it("DT-040-29 already_selected is not a condition row (shown on the badge)", async () => {
    const c = await renderRow(cond({ result: "fail", code: "already_selected" }));
    expect(byTestId(c, "condition-row")).toBeNull();
  });

  it("unknown new code: result icon + cond.row when values exist", async () => {
    const c = await renderRow(cond({ type: "min_score", result: "unknown", code: "brand_new_code", threshold: "80", user_value: "?" }));
    expect(icon(c)).toBe("?");
    expect(byTestId(c, "cond-row")).not.toBeNull();
  });
});
