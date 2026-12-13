import { describe, expect, it } from "vitest";
import { apiFor, err, fakeServer, fakeWebApp, ok } from "../test/harness";
import { config20261008, meA } from "../test/fixtures";
import { boot } from "./flows";
import {
  decideStartRoute,
  decodeBase64Url,
  encodeStartParam,
  icsFileName,
  isNoticeId,
  parseNoticeTarget,
} from "./startRoute";

const noProfile = { profile: null, expiry: null };

describe("DT-040-5..8 start route", () => {
  it("DT-040-5 GET /config fails → common.retry only, no other request", async () => {
    const { port, record } = fakeWebApp();
    const server = fakeServer({ "GET /config": err(503, "unavailable") });
    expect(await boot(port, apiFor(server, port), "")).toEqual({ kind: "retry" });
    expect(server.calls.map((c) => c.path)).toEqual(["/config"]);
    expect(record.ready).toBe(1);
    expect(record.expand).toBe(1);
    expect(decideStartRoute(false, null, "govuz:1")).toEqual({ screen: "retry" });
  });

  it("DT-040-6 profile null → onboarding, then the deep-linked notice", async () => {
    expect(decideStartRoute(true, noProfile, null)).toEqual({ screen: "onboarding", then: null });
    expect(decideStartRoute(true, noProfile, "govuz:231352")).toEqual({ screen: "onboarding", then: "govuz:231352" });
    const { port } = fakeWebApp();
    const server = fakeServer({ "GET /config": ok(config20261008), "GET /me": ok(noProfile) });
    const result = await boot(port, apiFor(server, port), "?notice=govuz%3A231352");
    expect(result.kind === "ready" && result.route).toEqual({ screen: "onboarding", then: "govuz:231352" });
    // REQ-040-2 order: /config before /me; config needs no auth, /me does.
    expect(server.calls.map((c) => c.path)).toEqual(["/config", "/me"]);
    expect(server.calls[0]!.headers.Authorization).toBeUndefined();
    expect(server.calls[1]!.headers.Authorization).toMatch(/^tma /);
  });

  it("DT-040-7 profile + notice target → that notice's detail", () => {
    expect(decideStartRoute(true, meA, "demo:x")).toEqual({ screen: "notice", noticeId: "demo:x" });
  });

  it("DT-040-8 profile, no target → home", async () => {
    expect(decideStartRoute(true, meA, null)).toEqual({ screen: "home" });
    const { port } = fakeWebApp({ languageCode: "ko" });
    const server = fakeServer({ "GET /config": ok(config20261008), "GET /me": ok(meA) });
    const result = await boot(port, apiFor(server, port), "");
    expect(result.kind === "ready" && result.route).toEqual({ screen: "home" });
    // REQ-040-8: profile.lang (uz) wins over language_code (ko).
    expect(result.kind === "ready" && result.lang).toBe("uz");
  });
});

describe("DT-040-38..40 notice deep link", () => {
  it("DT-040-38 ?notice= with a valid id wins over start_param (URL-decoded)", () => {
    expect(parseNoticeTarget("?notice=govuz%3A231352", null)).toBe("govuz:231352");
    expect(parseNoticeTarget("?notice=demo%3Awelding-2027_v1", "n-Z292dXo6MjMxMzUy")).toBe("demo:welding-2027_v1");
    expect(parseNoticeTarget("?notice=tme:12345", null)).toBe("tme:12345");
  });

  it("DT-040-39 bad/empty ?notice= falls back to start_param n-{base64url}", () => {
    expect(parseNoticeTarget("", "n-Z292dXo6MjMxMzUy")).toBe("govuz:231352");
    expect(parseNoticeTarget("?notice=", "n-Z292dXo6MjMxMzUy")).toBe("govuz:231352");
    expect(parseNoticeTarget("?notice=evil%3A1", "n-Z292dXo6MjMxMzUy")).toBe("govuz:231352");
    expect(encodeStartParam("govuz:231352")).toBe("n-Z292dXo6MjMxMzUy");
    expect(parseNoticeTarget("", encodeStartParam("demo:welding-2027"))).toBe("demo:welding-2027");
  });

  it("DT-040-40 no target: missing, not n-, padded/+// base64, empty, bad id", () => {
    expect(parseNoticeTarget("", null)).toBeNull();
    expect(parseNoticeTarget("", "x-Z292dXo6MjMxMzUy")).toBeNull();
    expect(parseNoticeTarget("", "n-Z292dXo6MjMx==")).toBeNull(); // padding (AC-040-5)
    expect(parseNoticeTarget("", "n-Z29+dXo6")).toBeNull();
    expect(parseNoticeTarget("", "n-Z29/dXo6")).toBeNull();
    expect(parseNoticeTarget("", "n-")).toBeNull();
    expect(parseNoticeTarget("", encodeStartParam("govuz:abc"))).toBeNull();
    expect(parseNoticeTarget("?notice=govuz%3A", null)).toBeNull();
    expect(decodeBase64Url("A")).toBeNull();
    expect(decodeBase64Url("_w")).toBeNull(); // 0xFF is not UTF-8
  });

  it("notice id format ([Q1]) and .ics file name", () => {
    expect(isNoticeId("govuz:1")).toBe(true);
    expect(isNoticeId("govuz:123456789012345678901")).toBe(false);
    expect(isNoticeId(`demo:${"a".repeat(40)}`)).toBe(true);
    expect(isNoticeId(`demo:${"a".repeat(41)}`)).toBe(false);
    expect(isNoticeId("demo:a b")).toBe(false);
    expect(icsFileName("govuz:231352")).toBe("govuz231352.ics");
    expect(icsFileName("demo:welding_2027-v1")).toBe("demowelding2027-v1.ics");
  });
});
