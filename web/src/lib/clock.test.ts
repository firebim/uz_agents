import { describe, expect, it } from "vitest";
import type { ConfigResponse } from "../types/contracts";
import { businessClockFromConfig, formatSnapshotAt, isIsoDate } from "./clock";

describe("clock (smoke)", () => {
  it("REQ-000-6 business date comes from GET /config, not the browser", () => {
    const config: ConfigResponse = {
      today: "2027-07-04",
      clock_source: "admin",
      demo_mode: true,
      languages: ["uz", "ru", "ko", "en"],
    };
    expect(businessClockFromConfig(config).today).toBe("2027-07-04");
    expect(() => businessClockFromConfig({ today: "2027-02-30" })).toThrow();
    expect(isIsoDate("2028-02-29")).toBe(true);
    expect(isIsoDate("2027-02-29")).toBe(false);
    expect(isIsoDate("2027-7-4")).toBe(false);
  });

  it("REQ-040-5 snapshot_at is shown as Asia/Tashkent YYYY-MM-DD HH:mm", () => {
    // AC-030-1: 2026-10-08T03:05Z -> [CACHED] 2026-10-08 08:05
    expect(formatSnapshotAt("2026-10-08T03:05:00Z")).toBe("2026-10-08 08:05");
    // AC-050-2: fixtures meta.json fetched_at -> [CACHED] 2026-12-13 12:44
    expect(formatSnapshotAt("2026-12-13T07:44:53Z")).toBe("2026-12-13 12:44");
    expect(formatSnapshotAt("2026-12-31T20:30:00+00:00")).toBe("2027-01-01 01:30");
    expect(() => formatSnapshotAt("not a date")).toThrow();
  });
});
