import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../api/client";
import { createMockPort } from "../telegram/mock";
import { apiFor, err, fakeServer, fakeWebApp, ok } from "../test/harness";
import { API } from "../test/fixtures";
import type { NotifyStatus } from "../types/contracts";
import { addToCalendar, askWriteAccessAfterOnboarding, enableNotify, showNotifyButton, WEBHOOK_LAG_MS } from "./calendar";

const notify = (dm_allowed: boolean | null): NotifyStatus => ({
  dm_status: dm_allowed === true ? "allowed" : dm_allowed === false ? "blocked" : "not_allowed",
  dm_allowed,
  notifier_mode: "dm",
});
const ID = "govuz:231352";
const SEND = `POST /me/notices/govuz%3A231352/calendar/send`;
const URL_ICS = `${API}/notices/govuz%3A231352/calendar.ics?lang=uz`;

function setup(opts: Parameters<typeof fakeWebApp>[0], routes: Parameters<typeof fakeServer>[0]) {
  const tg = fakeWebApp(opts);
  const server = fakeServer(routes);
  const api = apiFor(server, tg.port) as ApiClient;
  const waits: number[] = [];
  const wait = async (ms: number) => void waits.push(ms);
  return { ...tg, server, api, waits, wait };
}

describe("DT-040-30..37 calendar and write access", () => {
  it("DT-040-30 RealWebApp 6.9+, dm_allowed not true → requestWriteAccess once, answer ignored", async () => {
    for (const dm of [null, false]) {
      for (const answer of [true, false]) {
        const s = setup({ version: "7.0", writeAccess: [answer] }, { "GET /me/notify": ok(notify(dm)) });
        await askWriteAccessAfterOnboarding(s.port, s.api);
        expect(s.record.writeAccessPrompts).toBe(1);
      }
    }
  });

  it("DT-040-31 RealWebApp below 6.9 or dm_allowed=true → no request", async () => {
    const old = setup({ version: "6.8" }, { "GET /me/notify": ok(notify(null)) });
    await askWriteAccessAfterOnboarding(old.port, old.api);
    expect(old.record.writeAccessPrompts).toBe(0);
    expect(old.server.calls).toHaveLength(0);
    const allowed = setup({ version: "8.0" }, { "GET /me/notify": ok(notify(true)) });
    await askWriteAccessAfterOnboarding(allowed.port, allowed.api);
    expect(allowed.record.writeAccessPrompts).toBe(0);
  });

  it("DT-040-32 MockWebApp → no request after onboarding", async () => {
    const port = createMockPort({ search: "", language: "uz", open: vi.fn() });
    const spy = vi.spyOn(port, "requestWriteAccess");
    const server = fakeServer({});
    await askWriteAccessAfterOnboarding(port, apiFor(server, port)!);
    expect(spy).not.toHaveBeenCalled();
    expect(server.calls).toHaveLength(0);
  });

  it("DT-040-33 notify.enable: shown on Real 6.9+ while not allowed; re-read, then once more 2 s later", async () => {
    const s = setup(
      { version: "7.10", writeAccess: [true] },
      { "GET /me/notify": [ok(notify(null)), ok(notify(true))] },
    );
    expect(showNotifyButton(s.port, notify(null))).toBe(true);
    expect(showNotifyButton(s.port, notify(false))).toBe(true);
    expect(showNotifyButton(s.port, notify(true))).toBe(false);
    expect(showNotifyButton(s.port, null)).toBe(false);
    expect(showNotifyButton(fakeWebApp({ version: "6.8" }).port, notify(null))).toBe(false);
    expect(showNotifyButton(createMockPort({ search: "", language: null, open: vi.fn() }), notify(null))).toBe(false);

    const status = await enableNotify(s.port, s.api, s.wait);
    expect(status?.dm_allowed).toBe(true);
    expect(s.server.count("GET /me/notify")).toBe(2);
    expect(s.waits).toEqual([WEBHOOK_LAG_MS]);
    expect(WEBHOOK_LAG_MS).toBe(2000);

    const declined = setup({ version: "7.10", writeAccess: [false] }, { "GET /me/notify": ok(notify(null)) });
    expect(await enableNotify(declined.port, declined.api, declined.wait)).toBeNull();
    expect(declined.server.calls).toHaveLength(0);
  });

  it("DT-040-34 Real 8.0+ with downloadFile → downloadFile(url, {id alnum/-}.ics); true and false both end", async () => {
    for (const accepts of [true, false]) {
      const s = setup({ version: "8.0", downloadAccepts: accepts }, {});
      const outcome = await addToCalendar({ port: s.port, api: s.api, noticeId: ID, calendarUrl: URL_ICS, wait: s.wait });
      expect(outcome).toBe("downloaded");
      expect(s.record.downloads).toEqual([{ url: URL_ICS, file_name: "govuz231352.ics" }]);
      expect(s.server.calls).toHaveLength(0);
    }
  });

  it("DT-040-35 unsupported or downloadFile throws → bot send; 200 sent, 404/429/502 error.generic", async () => {
    const old = setup({ version: "7.10" }, { [SEND]: ok({ sent: true }) });
    expect(await addToCalendar({ port: old.port, api: old.api, noticeId: ID, calendarUrl: URL_ICS })).toBe("sent");
    expect(old.record.downloads).toHaveLength(0);

    const throws = setup({ version: "8.0", downloadThrows: true }, { [SEND]: ok({ sent: true }) });
    expect(await addToCalendar({ port: throws.port, api: throws.api, noticeId: ID, calendarUrl: URL_ICS })).toBe("sent");
    expect(throws.server.count(SEND)).toBe(1);

    for (const reply of [err(404, "calendar_unavailable"), err(429, "calendar_send_too_often"), err(502, "telegram_send_failed")]) {
      const s = setup({ version: "7.10" }, { [SEND]: reply });
      expect(await addToCalendar({ port: s.port, api: s.api, noticeId: ID, calendarUrl: URL_ICS })).toBe("error");
      expect(s.record.writeAccessPrompts).toBe(0);
    }
  });

  it("DT-040-36 409 write_access_required → requestWriteAccess → resend, 2 s retry once; declined/below 6.9 → error", async () => {
    const lag = setup({ version: "7.10", writeAccess: [true] }, {
      [SEND]: [err(409, "write_access_required"), err(409, "write_access_required"), ok({ sent: true })],
    });
    expect(await addToCalendar({ port: lag.port, api: lag.api, noticeId: ID, calendarUrl: URL_ICS, wait: lag.wait })).toBe("sent");
    expect(lag.server.count(SEND)).toBe(3);
    expect(lag.waits).toEqual([2000]);

    const never = setup({ version: "7.10", writeAccess: [true] }, { [SEND]: err(409, "write_access_required") });
    expect(await addToCalendar({ port: never.port, api: never.api, noticeId: ID, calendarUrl: URL_ICS, wait: never.wait })).toBe("error");
    expect(never.server.count(SEND)).toBe(3);

    const declined = setup({ version: "7.10", writeAccess: [false] }, { [SEND]: err(409, "write_access_required") });
    expect(await addToCalendar({ port: declined.port, api: declined.api, noticeId: ID, calendarUrl: URL_ICS })).toBe("error");
    expect(declined.server.count(SEND)).toBe(1);

    const old = setup({ version: "6.8" }, { [SEND]: err(409, "write_access_required") });
    expect(await addToCalendar({ port: old.port, api: old.api, noticeId: ID, calendarUrl: URL_ICS })).toBe("error");
    expect(old.record.writeAccessPrompts).toBe(0);
  });

  it("DT-040-37 MockWebApp → openLink(calendar_url), no request", async () => {
    const open = vi.fn();
    const port = createMockPort({ search: "", language: null, open });
    const server = fakeServer({});
    expect(await addToCalendar({ port, api: apiFor(server, port)!, noticeId: ID, calendarUrl: URL_ICS })).toBe("opened");
    expect(open).toHaveBeenCalledWith(URL_ICS);
    expect(server.calls).toHaveLength(0);
  });

  it("REQ-040-4 a 401 from bot send reaches the caller (gate)", async () => {
    const s = setup({ version: "7.10" }, { [SEND]: err(401, "auth_invalid") });
    await expect(addToCalendar({ port: s.port, api: s.api, noticeId: ID, calendarUrl: URL_ICS })).rejects.toMatchObject({ status: 401 });
  });
});
