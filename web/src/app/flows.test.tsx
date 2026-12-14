/**
 * 040 acceptance flows against fixed server fixtures (040 §5). The real API client,
 * real Telegram wrapper (over a fake `WebApp`) and real screens run; only `fetch` and
 * `window.Telegram.WebApp` are faked. No network call is made.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { createMockPort } from "../telegram/mock";
import { selectPort } from "../telegram/select";
import {
  allByTestId,
  byTestId,
  changeValue,
  click,
  err,
  fakeServer,
  fakeWebApp,
  ok,
  renderMiniApp,
  run,
  settle,
  submit,
  type Mounted,
} from "../test/harness";
import {
  config20261008,
  config20270704,
  DEMO_ID,
  demoWelding,
  demoWeldingDetail,
  industrySwitchA,
  industrySwitchAYes,
  industrySwitchClosed,
  industrySwitchClosedDetail,
  industrySwitchDetail,
  meA,
  meKo,
  NEWS_LIST_URL,
  shipbuildingA,
  shipbuildingDetail,
} from "../test/fixtures";
import type { MeResponse, NotifyStatus } from "../types/contracts";
import { FRAUD } from "../content/fraud";

const NO_PROFILE: MeResponse = { profile: null, expiry: null };
const NOTIFY_NULL: NotifyStatus = { dm_status: "not_allowed", dm_allowed: null, notifier_mode: "dm" };
const SWITCH = "govuz%3A231352";
const SHIP = "govuz%3A229236";

let app: Mounted | null = null;
afterEach(() => {
  app?.unmount();
  app = null;
  vi.restoreAllMocks();
});

const text = (el: Element | null) => el?.textContent ?? "";
const card = (root: ParentNode, id: string) => root.querySelector(`[data-testid="opportunity-card"][data-notice="${id}"]`);
const buttonWithText = (root: ParentNode, label: string) =>
  Array.from(root.querySelectorAll("button")).find((b) => b.textContent === label) ?? null;

async function fillOnboarding(root: ParentNode) {
  await changeValue(byTestId(root, "registered-year"), "2025");
  await changeValue(byTestId(root, "registered-month"), "2");
  await changeValue(root.querySelector("#industry"), "manufacturing");
  await changeValue(root.querySelector("#eps_topik_score"), "85");
  await changeValue(root.querySelector("#birth_year"), "1996");
}

function homeServer(extra: Parameters<typeof fakeServer>[0] = {}) {
  return fakeServer({
    "GET /config": ok(config20261008),
    "GET /me": ok(meA),
    "GET /opportunities": ok([industrySwitchA, shipbuildingA]),
    "GET /me/notify": ok(NOTIFY_NULL),
    [`GET /notices/${SWITCH}`]: ok(industrySwitchDetail),
    [`GET /notices/${SHIP}`]: ok(shipbuildingDetail),
    ...extra,
  });
}

describe("040 acceptance flows", () => {
  it("AC-040-1 first user: onboarding → reasoned verdicts, demo banner, [CACHED], no browser clock", async () => {
    // jsdom's Event constructor reads Date.now for `timeStamp`; only app-code callers count.
    const realNow = Date.now.bind(Date);
    const appCallers: string[] = [];
    vi.spyOn(Date, "now").mockImplementation(() => {
      // Skip "Error" and this mock; the caller is the first frame outside vitest's spy wrapper.
      const caller = (new Error().stack ?? "").split("\n").slice(2).find((f) => !/node_modules[\\/]vitest/.test(f)) ?? "";
      if (/[\\/]web[\\/]src[\\/]/.test(caller)) appCallers.push(caller.trim());
      return realNow();
    });
    const tg = fakeWebApp({ version: "8.0", languageCode: "uz" });
    const server = fakeServer({
      "GET /config": ok(config20261008),
      "GET /me": ok(NO_PROFILE),
      "PUT /me/profile": ok(meA),
      "GET /me/notify": ok(NOTIFY_NULL),
      "GET /opportunities": ok([industrySwitchA, shipbuildingA]),
    });
    const r = await renderMiniApp({ port: tg.port, server });
    app = r;
    const t = r.i18n.t.bind(r.i18n);
    const root = r.container;

    expect(byTestId(root, "onboarding")).not.toBeNull();
    expect(text(byTestId(root, "clock-banner"))).toBe(t("demo.clock_banner", { date: "2026-10-08" }));
    // REQ-040-9: nothing that identifies a person is asked.
    expect(root.querySelectorAll("input, select")).toHaveLength(7);

    await fillOnboarding(root);
    await submit(byTestId(root, "profile-form"));

    const put = server.calls.find((c) => c.method === "PUT")!;
    expect(put.path).toBe("/me/profile");
    expect(put.body).toEqual({
      registered_ym: "2025-02",
      expiry_date_exact: null,
      industry: "manufacturing",
      eps_topik_score: 85,
      birth_year: 1996,
      selected: false,
      lang: "uz",
    });
    expect(tg.record.writeAccessPrompts).toBe(1); // DT-040-30

    expect(byTestId(root, "home")).not.toBeNull();
    expect(text(byTestId(root, "clock-banner"))).toBe(t("demo.clock_banner", { date: "2026-10-08" }));
    expect(text(byTestId(root, "expiry-value"))).toBe("2027-02");
    expect(text(byTestId(root, "expiry-day"))).toBe("D-116");

    const ship = card(root, "govuz:229236")!;
    expect(text(byTestId(ship, "badge"))).toBe(`✗${t("status.not_eligible")}`);
    expect(text(byTestId(ship, "cond-row"))).toBe(
      t("cond.row", { threshold: "2027-08-05", user_value: "2027-02-01~2027-02-28" }),
    );
    const sw = card(root, "govuz:231352")!;
    expect(text(byTestId(sw, "badge"))).toBe(`?${t("status.needs_check")}`);
    for (const c of [ship, sw]) {
      expect(text(byTestId(c, "source-label"))).toMatch(/^\[CACHED\] 2026-12-13 12:4\d$/);
      expect(buttonWithText(c, t("common.source_link"))).not.toBeNull();
    }
    // Server order kept (REQ-040-14).
    expect(allByTestId(root, "opportunity-card").map((c) => c.dataset.notice)).toEqual(["govuz:231352", "govuz:229236"]);
    expect(appCallers).toEqual([]);
  });

  it("AC-040-2 self-report yes → eligible, calendar via downloadFile, home card updated", async () => {
    const tg = fakeWebApp({ version: "8.0" });
    const server = homeServer({ [`PUT /me/notices/${SWITCH}/self-report`]: ok(industrySwitchAYes) });
    const r = await renderMiniApp({ port: tg.port, server });
    app = r;
    const t = r.i18n.t.bind(r.i18n);
    const root = r.container;

    await click(card(root, "govuz:231352"));
    expect(byTestId(root, "notice-detail")).not.toBeNull();
    expect(tg.record.backVisible).toBe(true); // REQ-040-7
    // Opened from the home list: no include_closed fetch (REQ-040-16).
    expect(server.count("GET /opportunities?include_closed=true")).toBe(0);

    await click(byTestId(root, "selfreport-yes"));
    const put = server.calls.find((c) => c.method === "PUT")!;
    expect(put.path).toBe(`/me/notices/${SWITCH}/self-report`);
    expect(put.body).toEqual({ on_list: "yes" });
    expect(text(byTestId(root, "badge"))).toBe(`✓${t("status.eligible")}`);
    expect(byTestId(root, "selfreport-yes")!.getAttribute("aria-pressed")).toBe("true");

    await click(byTestId(root, "calendar-button"));
    expect(tg.record.downloads).toEqual([{ url: industrySwitchDetail.calendar_url, file_name: "govuz231352.ics" }]);

    await run(tg.pressBack); // Telegram BackButton
    expect(byTestId(root, "home")).not.toBeNull();
    expect(tg.record.backVisible).toBe(false);
    expect(byTestId(card(root, "govuz:231352")!, "badge")!.dataset.status).toBe("eligible");
  });

  it("AC-040-3 calendar through the bot: 409, allow, 409, 2 s, 200 → notice.calendar_sent; 429 → error.generic only", async () => {
    const tg = fakeWebApp({ version: "7.10", writeAccess: [true] });
    const SEND = `POST /me/notices/${SWITCH}/calendar/send`;
    const server = homeServer({
      "GET /opportunities": ok([industrySwitchAYes, shipbuildingA]),
      [SEND]: [err(409, "write_access_required"), err(409, "write_access_required"), ok({ sent: true })],
    });
    const r = await renderMiniApp({ port: tg.port, server });
    app = r;
    const t = r.i18n.t.bind(r.i18n);
    await click(card(r.container, "govuz:231352"));
    await click(byTestId(r.container, "calendar-button"));
    expect(tg.record.downloads).toHaveLength(0);
    expect(server.count(SEND)).toBe(3);
    expect(tg.record.writeAccessPrompts).toBe(1);
    expect(r.waits).toEqual([2000]);
    expect(text(byTestId(r.container, "calendar-result"))).toBe(t("notice.calendar_sent"));
    app.unmount();

    const tg2 = fakeWebApp({ version: "7.10", writeAccess: [true] });
    const server2 = homeServer({
      "GET /opportunities": ok([industrySwitchAYes, shipbuildingA]),
      [SEND]: err(429, "calendar_send_too_often"),
    });
    const r2 = await renderMiniApp({ port: tg2.port, server: server2 });
    app = r2;
    await click(card(r2.container, "govuz:231352"));
    await click(byTestId(r2.container, "calendar-button"));
    expect(server2.count(SEND)).toBe(1);
    expect(tg2.record.writeAccessPrompts).toBe(0);
    expect(text(byTestId(r2.container, "calendar-result"))).toBe(t("error.generic"));
  });

  it("AC-040-4 outside Telegram: no-flag build → gate with 0 requests; mock build → [MOCK] + `mock 7`; 401 → gate", async () => {
    const none = await selectPort({ webApp: null, allowMock: false, loadMock: vi.fn() });
    const quiet = fakeServer({});
    const r1 = await renderMiniApp({ port: none, server: quiet });
    app = r1;
    expect(byTestId(r1.container, "gate")!.textContent).toBe(r1.i18n.t("gate.open_in_telegram"));
    expect(byTestId(r1.container, "clock-banner")).toBeNull();
    expect(quiet.calls).toHaveLength(0);
    app.unmount();

    const open = vi.fn();
    const mock = await selectPort({
      webApp: null,
      allowMock: true,
      loadMock: async () => createMockPort({ search: "?mock_user=7", language: "uz", open }),
    });
    const server = homeServer();
    const r2 = await renderMiniApp({ port: mock, server });
    app = r2;
    expect(text(byTestId(r2.container, "mock-token"))).toBe("[MOCK]");
    expect(byTestId(r2.container, "home")).not.toBeNull();
    expect(byTestId(r2.container, "notify-enable")).toBeNull(); // DT-040-33
    const authed = server.calls.filter((c) => c.path !== "/config");
    expect(authed.length).toBeGreaterThan(0);
    for (const c of authed) expect(c.headers.Authorization).toBe("mock 7");
    // Mock '←' instead of the Telegram BackButton (REQ-040-7).
    await click(card(r2.container, "govuz:231352"));
    await click(byTestId(r2.container, "mock-back"));
    expect(byTestId(r2.container, "home")).not.toBeNull();
    app.unmount();

    const refused = fakeServer({ "GET /config": ok(config20261008), "GET /me": err(401, "auth_mock_disabled") });
    const r3 = await renderMiniApp({ port: createMockPort({ search: "?mock_user=7", language: null, open }), server: refused });
    app = r3;
    expect(byTestId(r3.container, "gate")).not.toBeNull();
    expect(text(byTestId(r3.container, "mock-token"))).toBe("[MOCK]");
    expect(refused.count("GET /me")).toBe(1); // no retry (REQ-040-4)
  });

  it("AC-040-5 bot deep link opens the notice detail directly (?notice=, n-base64url, padded → home)", async () => {
    const routes = {
      "GET /config": ok(config20270704),
      "GET /me": ok(meKo),
      "GET /opportunities?include_closed=true": ok([demoWelding, industrySwitchClosed]),
      "GET /opportunities": ok([demoWelding]),
      "GET /me/notify": ok(NOTIFY_NULL),
      [`GET /notices/demo%3Awelding-2027`]: ok(demoWeldingDetail),
      [`GET /notices/${SWITCH}`]: ok(industrySwitchClosedDetail),
    };
    const tg = fakeWebApp({ version: "8.0", languageCode: "en" });
    const server = fakeServer(routes);
    const r = await renderMiniApp({ port: tg.port, server, search: "?notice=demo%3Awelding-2027" });
    app = r;
    const root = r.container;
    const t = r.i18n.getFixedT("ko");

    expect(r.i18n.language).toBe("ko"); // profile.lang beats language_code=en
    expect(server.calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      "GET /config",
      "GET /me",
      "GET /opportunities?include_closed=true",
      "GET /notices/demo%3Awelding-2027",
    ]);
    const detail = byTestId(root, "notice-detail")!;
    expect(detail.dataset.notice).toBe(DEMO_ID);
    expect(text(byTestId(root, "source-label"))).toBe("[DEMO]");
    expect(text(byTestId(root, "date-line"))).toBe(`${t("notice.deadline", { date: "2027-07-14" })}D-10`);
    const rows = allByTestId(root, "condition-row");
    expect(rows).toHaveLength(2);
    for (const row of rows) expect(row.querySelector("blockquote")).not.toBeNull();
    expect(byTestId(root, "calendar-button")!.textContent).toBe(t("notice.calendar"));
    await click(buttonWithText(root, t("common.source_link")));
    expect(tg.record.openLink).toEqual([NEWS_LIST_URL]);

    await run(tg.pressBack);
    expect(byTestId(root, "home")).not.toBeNull();
    app.unmount();

    const tg2 = fakeWebApp({ version: "8.0", startParam: "n-Z292dXo6MjMxMzUy" });
    const r2 = await renderMiniApp({ port: tg2.port, server: fakeServer(routes) });
    app = r2;
    expect(byTestId(r2.container, "notice-detail")!.dataset.notice).toBe("govuz:231352");
    expect(text(byTestId(r2.container, "source-label"))).toMatch(/^\[CACHED\] /);
    expect(text(byTestId(r2.container, "date-line"))).toBe(t("notice.closed"));
    expect(byTestId(r2.container, "calendar-button")).toBeNull();
    expect(byTestId(r2.container, "selfreport-yes")).toBeNull(); // closed hides self-report
    app.unmount();

    const tg3 = fakeWebApp({ version: "8.0", startParam: "n-Z292dXo6MjMx==" });
    const r3 = await renderMiniApp({ port: tg3.port, server: fakeServer(routes) });
    app = r3;
    expect(byTestId(r3.container, "home")).not.toBeNull();
    expect(byTestId(r3.container, "notice-detail")).toBeNull();
  });
});

describe("040 principle boundaries", () => {
  it("REQ-040-24 fraud page sends no request and has no input", async () => {
    const tg = fakeWebApp();
    const server = homeServer();
    const r = await renderMiniApp({ port: tg.port, server });
    app = r;
    const before = server.calls.length;
    await click(byTestId(r.container, "fraud-entry"));
    const page = byTestId(r.container, "fraud")!;
    expect(page.textContent).toContain(r.i18n.t("fraud.body"));
    for (const q of FRAUD.quotes) expect(page.textContent).toContain(q);
    expect(page.textContent).toContain("1282");
    expect(page.querySelectorAll("input, textarea, select, form")).toHaveLength(0);
    for (const b of Array.from(page.querySelectorAll("button"))) await click(b);
    expect(server.calls.length).toBe(before);
    expect(tg.record.openTelegramLink).toEqual([FRAUD.anticorruption.telegramUrl]);
    expect(tg.record.openLink).toContain(FRAUD.licensedAgenciesUrl);
    expect(tg.record.backVisible).toBe(true);
  });

  it("REQ-040-25 no web storage, and no X-Admin-Token on any request", async () => {
    const touched = [
      vi.spyOn(Storage.prototype, "setItem"),
      vi.spyOn(Storage.prototype, "getItem"),
      vi.spyOn(Storage.prototype, "removeItem"),
    ];
    const tg = fakeWebApp();
    const server = homeServer({
      "GET /me": [ok(NO_PROFILE), ok(meA)],
      "PUT /me/profile": ok(meA),
      [`PUT /me/notices/${SWITCH}/self-report`]: ok(industrySwitchAYes),
    });
    const r = await renderMiniApp({ port: tg.port, server });
    app = r;
    await fillOnboarding(r.container);
    await submit(byTestId(r.container, "profile-form"));
    await click(card(r.container, "govuz:231352"));
    await click(byTestId(r.container, "selfreport-yes"));
    for (const spy of touched) expect(spy).not.toHaveBeenCalled();
    expect(server.calls.length).toBeGreaterThan(4);
    for (const c of server.calls) {
      for (const h of Object.keys(c.headers)) expect(["Accept", "Authorization", "Content-Type"]).toContain(h);
    }
  });
});

describe("040 screen rules", () => {
  it("REQ-040-10 out-of-range score/birth year → field error, nothing sent", async () => {
    const server = fakeServer({ "GET /config": ok(config20261008), "GET /me": ok(NO_PROFILE) });
    const r = await renderMiniApp({ port: fakeWebApp().port, server });
    app = r;
    await fillOnboarding(r.container);
    await changeValue(r.container.querySelector("#eps_topik_score"), "201");
    await changeValue(r.container.querySelector("#birth_year"), "2027");
    await submit(byTestId(r.container, "profile-form"));
    expect(server.count("PUT /me/profile")).toBe(0);
    expect(text(byTestId(r.container, "error-eps_topik_score"))).toBe(r.i18n.t("error.invalid_input"));
    expect(text(byTestId(r.container, "error-birth_year"))).toBe(r.i18n.t("error.invalid_input"));
    // Registration year options: today − 4 … today (REQ-040-10).
    const years = Array.from(byTestId(r.container, "registered-year")!.querySelectorAll("option")).map((o) => o.value);
    expect(years).toEqual(["", "2022", "2023", "2024", "2025", "2026"]);
    await changeValue(byTestId(r.container, "registered-year"), "2026");
    const months = Array.from(byTestId(r.container, "registered-month")!.querySelectorAll("option")).map((o) => o.value);
    expect(months.at(-1)).toBe("10");
  });

  it("REQ-040-11 422 registration_in_future → on the field, inputs kept; other 422 → above the form", async () => {
    const server = fakeServer({
      "GET /config": ok(config20261008),
      "GET /me": ok(NO_PROFILE),
      "PUT /me/profile": [err(422, "registration_in_future"), err(422, "expiry_before_registration"), err(422, "something_else")],
    });
    const r = await renderMiniApp({ port: fakeWebApp().port, server });
    app = r;
    const invalid = r.i18n.t("error.invalid_input");
    await fillOnboarding(r.container);
    await submit(byTestId(r.container, "profile-form"));
    expect(text(byTestId(r.container, "error-registered_ym"))).toBe(invalid);
    expect((r.container.querySelector("#eps_topik_score") as HTMLInputElement).value).toBe("85");
    await submit(byTestId(r.container, "profile-form"));
    expect(text(byTestId(r.container, "error-expiry_date_exact"))).toBe(invalid);
    await submit(byTestId(r.container, "profile-form"));
    expect(text(byTestId(r.container, "error-form"))).toBe(invalid);
    expect(byTestId(r.container, "onboarding")).not.toBeNull();
  });

  it("REQ-040-12 onboarding with a deep link returns to that notice after saving", async () => {
    const server = homeServer({
      "GET /me": ok(NO_PROFILE),
      "PUT /me/profile": ok(meA),
      "GET /opportunities?include_closed=true": ok([industrySwitchA, shipbuildingA]),
    });
    const r = await renderMiniApp({ port: fakeWebApp().port, server, search: "?notice=govuz%3A229236" });
    app = r;
    expect(byTestId(r.container, "onboarding")).not.toBeNull();
    await fillOnboarding(r.container);
    await submit(byTestId(r.container, "profile-form"));
    expect(byTestId(r.container, "notice-detail")!.dataset.notice).toBe("govuz:229236");
  });

  it("REQ-040-13 profile save drops and re-reads opportunities; selected shows profile.selected", async () => {
    const selectedMe: MeResponse = { ...meA, profile: { ...meA.profile!, selected: true } };
    const server = homeServer({ "PUT /me/profile": ok(selectedMe) });
    const r = await renderMiniApp({ port: fakeWebApp().port, server });
    app = r;
    expect(server.count("GET /opportunities")).toBe(1);
    await click(byTestId(r.container, "nav-profile"));
    await click(byTestId(r.container, "selected"));
    await submit(byTestId(r.container, "profile-form"));
    expect((server.calls.find((c) => c.method === "PUT")!.body as { selected: boolean }).selected).toBe(true);
    expect(byTestId(r.container, "home")).not.toBeNull();
    expect(server.count("GET /opportunities")).toBe(2);
    expect(text(byTestId(r.container, "selected-note"))).toBe(r.i18n.t("profile.selected"));
  });

  it("REQ-040-8 language change with a profile saves lang at once, other values unchanged", async () => {
    const server = homeServer({ "PUT /me/profile": ok({ ...meA, profile: { ...meA.profile!, lang: "ko" } }) });
    const r = await renderMiniApp({ port: fakeWebApp().port, server });
    app = r;
    await click(byTestId(r.container, "nav-profile"));
    await changeValue(r.container.querySelector("#lang"), "ko");
    await settle();
    expect(server.calls.find((c) => c.method === "PUT")!.body).toEqual({ ...meA.profile, lang: "ko" });
    expect(r.i18n.language).toBe("ko");
  });

  it("REQ-040-18 failed self-report reverts the choice and shows error.generic", async () => {
    const server = homeServer({ [`PUT /me/notices/${SWITCH}/self-report`]: err(500, "boom") });
    const r = await renderMiniApp({ port: fakeWebApp().port, server });
    app = r;
    await click(card(r.container, "govuz:231352"));
    await click(byTestId(r.container, "selfreport-yes"));
    expect(byTestId(r.container, "selfreport-unknown")!.getAttribute("aria-pressed")).toBe("true");
    expect(text(byTestId(r.container, "flash"))).toBe(r.i18n.t("error.generic"));
  });

  it("REQ-040-19 notice 404 or malformed target → home (error.generic only for 404)", async () => {
    const server = homeServer({
      "GET /notices/govuz%3A999": err(404, "notice_not_found"),
      "GET /opportunities?include_closed=true": ok([]),
    });
    const r = await renderMiniApp({ port: fakeWebApp().port, server, search: "?notice=govuz%3A999" });
    app = r;
    expect(byTestId(r.container, "home")).not.toBeNull();
    expect(text(byTestId(r.container, "flash"))).toBe(r.i18n.t("error.generic"));
    app.unmount();
    const r2 = await renderMiniApp({ port: fakeWebApp().port, server: homeServer(), search: "?notice=bogus" });
    app = r2;
    expect(byTestId(r2.container, "home")).not.toBeNull();
    expect(byTestId(r2.container, "flash")).toBeNull();
  });

  it("REQ-040-14 empty list → home.empty; fraud entry always visible; DT-040-33 notify button flow", async () => {
    const tg = fakeWebApp({ version: "7.0", writeAccess: [true] });
    const server = homeServer({
      "GET /opportunities": ok([]),
      "GET /me/notify": [ok(NOTIFY_NULL), ok(NOTIFY_NULL), ok({ ...NOTIFY_NULL, dm_status: "allowed", dm_allowed: true })],
    });
    const r = await renderMiniApp({ port: tg.port, server });
    app = r;
    expect(text(byTestId(r.container, "home-empty"))).toBe(r.i18n.t("home.empty"));
    expect(byTestId(r.container, "fraud-entry")).not.toBeNull();
    await click(byTestId(r.container, "notify-enable"));
    expect(r.waits).toEqual([2000]);
    expect(byTestId(r.container, "notify-enable")).toBeNull();
  });

  it("DT-040-5 /config failure shows only common.retry; retry boots again", async () => {
    const server = fakeServer({
      "GET /config": [err(503, "down"), ok(config20261008)],
      "GET /me": ok(meA),
      "GET /opportunities": ok([]),
      "GET /me/notify": ok(NOTIFY_NULL),
    });
    const r = await renderMiniApp({ port: fakeWebApp().port, server });
    app = r;
    expect(text(byTestId(r.container, "retry"))).toBe(r.i18n.t("common.retry"));
    expect(byTestId(r.container, "clock-banner")).toBeNull();
    expect(server.calls).toHaveLength(1);
    await click(byTestId(r.container, "retry"));
    expect(byTestId(r.container, "home")).not.toBeNull();
  });
});
