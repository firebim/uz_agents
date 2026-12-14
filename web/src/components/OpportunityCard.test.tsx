import { I18nextProvider } from "react-i18next";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createI18n } from "../i18n";
import { badgeView, dateLine } from "../lib/display";
import { byTestId, click, mount, type Mounted } from "../test/harness";
import { cond, industrySwitchA, shipbuildingA } from "../test/fixtures";
import type { NoticeBrief, Opportunity } from "../types/contracts";
import { OpportunityCard } from "./OpportunityCard";

const i18n = createI18n("ko");
const t = i18n.t.bind(i18n);
let mounted: Mounted | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

async function renderCard(o: Opportunity, onOpenSource = vi.fn(), onOpen = vi.fn()) {
  mounted = await mount(
    <I18nextProvider i18n={i18n}>
      <OpportunityCard opportunity={o} onOpen={onOpen} onOpenSource={onOpenSource} />
    </I18nextProvider>,
  );
  return mounted.container;
}

const withStatus = (status: Opportunity["eligibility"]["status"], codes: string[] = []): Opportunity => ({
  ...shipbuildingA,
  eligibility: { ...shipbuildingA.eligibility, status, codes, conditions: [] },
});
const withNotice = (n: Partial<NoticeBrief>): Opportunity => ({
  ...industrySwitchA,
  notice: { ...industrySwitchA.notice, ...n },
});

describe("DT-040-10..18 badge and date line", () => {
  it("DT-040-10 eligible → ✓ status.eligible, calendar allowed, no card condition row", async () => {
    const c = await renderCard(withStatus("eligible"));
    expect(byTestId(c, "badge")!.textContent).toBe(`✓${t("status.eligible")}`);
    expect(badgeView({ status: "eligible", codes: [] }).calendarAllowed).toBe(true);
    expect(byTestId(c, "condition-row")).toBeNull();
  });

  it("DT-040-11 needs_check → ? status.needs_check, calendar allowed", async () => {
    const c = await renderCard(industrySwitchA);
    expect(byTestId(c, "badge")!.textContent).toBe(`?${t("status.needs_check")}`);
    expect(badgeView({ status: "needs_check", codes: ["x"] }).calendarAllowed).toBe(true);
    // Card shows the first code's row (on_list_unknown) without self-report buttons.
    expect(byTestId(c, "condition-row")!.textContent).toContain(t("selfreport.question"));
    expect(byTestId(c, "selfreport-yes")).toBeNull();
  });

  it("DT-040-12 not_eligible without already_selected → ✗ status.not_eligible, no calendar", async () => {
    const c = await renderCard(shipbuildingA);
    expect(byTestId(c, "badge")!.textContent).toBe(`✗${t("status.not_eligible")}`);
    expect(badgeView(shipbuildingA.eligibility)).toMatchObject({ calendarAllowed: false, selected: false });
    expect(byTestId(c, "cond-row")!.textContent).toBe(
      t("cond.row", { threshold: "2027-08-05", user_value: "2027-02-01~2027-02-28" }),
    );
  });

  it("DT-040-13 not_eligible with already_selected → ✗ + profile.selected, no calendar", async () => {
    const o = withStatus("not_eligible", ["already_selected"]);
    o.eligibility.conditions = [cond({ result: "fail", code: "already_selected" })];
    const c = await renderCard(o);
    expect(byTestId(c, "badge")!.textContent).toBe(`✗${t("status.not_eligible")}${t("profile.selected")}`);
    expect(badgeView(o.eligibility).calendarAllowed).toBe(false);
    expect(byTestId(c, "condition-row")).toBeNull(); // DT-040-29
  });

  it("DT-040-14 open + deadline → notice.deadline + D", async () => {
    const c = await renderCard(withNotice({ phase: "open", deadline: "2026-10-18", days_left: 10 }));
    expect(byTestId(c, "date-line")!.textContent).toBe(`${t("notice.deadline", { date: "2026-10-18" })}D-10`);
    expect(dateLine({ phase: "open", open_on: null, deadline: "2026-10-08", days_left: 0 })).toEqual([
      { key: "notice.deadline", date: "2026-10-08", day: "D-day" },
    ]);
  });

  it("DT-040-15 upcoming + open_on + deadline → notice.upcoming + notice.deadline + D", async () => {
    const c = await renderCard(withNotice({ phase: "upcoming", open_on: "2026-10-20", deadline: "2026-10-30", days_left: 22 }));
    expect(byTestId(c, "date-line")!.textContent).toBe(
      `${t("notice.upcoming", { date: "2026-10-20" })}${t("notice.deadline", { date: "2026-10-30" })}D-22`,
    );
  });

  it("DT-040-16 upcoming + open_on, deadline null → notice.upcoming only", async () => {
    const c = await renderCard(withNotice({ phase: "upcoming", open_on: "2026-10-20", deadline: null, days_left: null }));
    expect(byTestId(c, "date-line")!.textContent).toBe(t("notice.upcoming", { date: "2026-10-20" }));
  });

  it("DT-040-17 open, deadline null → no date line", async () => {
    const c = await renderCard(withNotice({ phase: "open", deadline: null, days_left: null }));
    expect(byTestId(c, "date-line")).toBeNull();
  });

  it("DT-040-18 closed → notice.closed", async () => {
    const c = await renderCard(withNotice({ phase: "closed", deadline: "2026-10-01", days_left: null }));
    expect(byTestId(c, "date-line")!.textContent).toBe(t("notice.closed"));
  });

  it("REQ-040-21 card shows [CACHED] + Tashkent time and opens the source link", async () => {
    const onOpenSource = vi.fn();
    const onOpen = vi.fn();
    const c = await renderCard(shipbuildingA, onOpenSource, onOpen);
    expect(byTestId(c, "source-label")!.textContent).toBe("[CACHED] 2026-12-13 12:44");
    await click(Array.from(c.querySelectorAll("button")).find((b) => b.textContent === t("common.source_link"))!);
    expect(onOpenSource).toHaveBeenCalledWith("https://gov.uz/en/migration/news/view/229236");
    expect(onOpen).not.toHaveBeenCalled();
    await click(byTestId(c, "opportunity-card"));
    expect(onOpen).toHaveBeenCalledWith("govuz:229236");
  });
});
