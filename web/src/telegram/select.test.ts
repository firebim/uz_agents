import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, sep } from "node:path";
import { describe, expect, it, vi } from "vitest";
import { apiFor, err, fakeServer, fakeWebApp, ok } from "../test/harness";
import { config20261008 } from "../test/fixtures";
import { boot } from "../app/flows";
import { createMockPort, mockUserId } from "./mock";
import { applyTheme, LIGHT_PALETTE, openSourceLink } from "./port";
import { decideWrapper, selectPort, telegramWebApp } from "./select";

const mockEnv = (search = "") => ({ search, language: "en-US", open: vi.fn() });

describe("DT-040-1..4 select wrapper", () => {
  it("DT-040-1 inside Telegram → RealWebApp with `tma <initData>`, whatever the mock flag", async () => {
    const { webApp } = fakeWebApp();
    for (const allowMock of [true, false]) {
      const loadMock = vi.fn();
      const port = await selectPort({ webApp, allowMock, loadMock });
      expect(port?.kind).toBe("real");
      expect(port?.authHeader()).toBe(`tma ${webApp.initData}`);
      expect(loadMock).not.toHaveBeenCalled();
    }
    expect(decideWrapper(true, false)).toBe("real");
  });

  it("DT-040-1 'inside' means non-empty initData; a missing script is outside", () => {
    expect(telegramWebApp({ Telegram: { WebApp: { initData: "a=1" } } })).not.toBeNull();
    expect(telegramWebApp({ Telegram: { WebApp: { initData: "" } } })).toBeNull();
    expect(telegramWebApp({})).toBeNull();
    expect(telegramWebApp(undefined)).toBeNull();
  });

  it("DT-040-2 outside + VITE_ALLOW_MOCK_WEBAPP=true → MockWebApp, `mock <id>` from ?mock_user= (else 1)", async () => {
    const port = await selectPort({
      webApp: null,
      allowMock: true,
      loadMock: async () => createMockPort(mockEnv("?mock_user=7")),
    });
    expect(port?.kind).toBe("mock");
    expect(port?.authHeader()).toBe("mock 7");
    expect(mockUserId("")).toBe(1);
    expect(mockUserId("?mock_user=0")).toBe(1);
    expect(mockUserId("?mock_user=-3")).toBe(1);
    expect(mockUserId("?mock_user=abc")).toBe(1);
    expect(mockUserId("?mock_user=12")).toBe(12);
  });

  it("DT-040-2 MockWebApp: no-op ready/expand, light palette, version false, write access true, links in a new tab", () => {
    const env = mockEnv("?start=n-abc");
    const port = createMockPort(env);
    expect(port.isVersionAtLeast("6.0")).toBe(false);
    expect(port.downloadFile).toBeUndefined();
    expect(port.theme().params).toEqual(LIGHT_PALETTE);
    expect(port.languageCode()).toBe("en-US");
    expect(port.startParam()).toBe("n-abc");
    const cb = vi.fn();
    port.requestWriteAccess(cb);
    expect(cb).toHaveBeenCalledWith(true);
    openSourceLink(port, "https://t.me/anticor_migrationbot");
    expect(env.open).toHaveBeenCalledWith("https://t.me/anticor_migrationbot");
  });

  it("DT-040-3 outside + flag off → no wrapper, gate only, zero requests", async () => {
    const loadMock = vi.fn();
    const port = await selectPort({ webApp: null, allowMock: false, loadMock });
    expect(port).toBeNull();
    expect(loadMock).not.toHaveBeenCalled();
    const server = fakeServer({});
    expect(await boot(port, apiFor(server, port), "")).toEqual({ kind: "gate", config: null });
    expect(server.calls).toHaveLength(0);
  });

  it("DT-040-4 MockWebApp + server 401 auth_mock_disabled → gate", async () => {
    const port = createMockPort(mockEnv("?mock_user=3"));
    const server = fakeServer({
      "GET /config": ok(config20261008),
      "GET /me": err(401, "auth_mock_disabled"),
    });
    const result = await boot(port, apiFor(server, port), "");
    expect(result.kind).toBe("gate");
    expect(server.calls.find((c) => c.path === "/me")?.headers.Authorization).toBe("mock 3");
  });

  it("DT-040-4 MockWebApp never authenticates against a non-demo API (demo_mode=false)", async () => {
    const port = createMockPort(mockEnv());
    const server = fakeServer({ "GET /config": ok({ ...config20261008, demo_mode: false, clock_source: "system" }) });
    expect((await boot(port, apiFor(server, port), "")).kind).toBe("gate");
    expect(server.count("GET /me")).toBe(0);
  });
});

describe("RealWebApp wrapper", () => {
  it("REQ-040-6 themeParams → --tg-theme-* with per-variable fallback", () => {
    const { port } = fakeWebApp();
    const root = document.createElement("div");
    applyTheme({ ...port.theme(), params: { bg_color: "#101010", text_color: "red" } }, root);
    expect(root.style.getPropertyValue("--tg-theme-bg-color")).toBe("#101010");
    expect(root.style.getPropertyValue("--tg-theme-text-color")).toBe(LIGHT_PALETTE.text_color);
    expect(root.style.getPropertyValue("--tg-theme-link-color")).toBe(LIGHT_PALETTE.link_color);
  });

  it("REQ-040-21 t.me links use openTelegramLink, others openLink, non-https none", () => {
    const { port, record } = fakeWebApp();
    openSourceLink(port, "https://t.me/x");
    openSourceLink(port, "https://gov.uz/en/migration/news/view/1");
    openSourceLink(port, "javascript:alert(1)");
    expect(record.openTelegramLink).toEqual(["https://t.me/x"]);
    expect(record.openLink).toEqual(["https://gov.uz/en/migration/news/view/1"]);
  });

  it("version guard: requestWriteAccess below 6.9 answers false without calling Telegram", () => {
    const { port, record } = fakeWebApp({ version: "6.2" });
    const cb = vi.fn();
    port.requestWriteAccess(cb);
    expect(cb).toHaveBeenCalledWith(false);
    expect(record.writeAccessPrompts).toBe(0);
    expect(port.downloadFile).toBeUndefined();
  });
});

// ---- static source checks (same rules as the CI scripts, run locally too) ----

const SRC = join(import.meta.dirname, "..");
function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return sourceFiles(full);
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) && !full.includes(`${sep}test${sep}`) ? [full] : [];
  });
}
const rel = (f: string) => relative(SRC, f).split(sep).join("/");

describe("source rules", () => {
  it("REQ-040-1 window.Telegram is read only inside web/src/telegram/", () => {
    expect(sourceFiles(SRC).map(rel)).toContain("telegram/select.ts");
    const offenders = sourceFiles(SRC)
      .filter((f) => !rel(f).startsWith("telegram/"))
      .filter((f) => /window\s*\.\s*Telegram/.test(readFileSync(f, "utf8")));
    expect(offenders.map(rel)).toEqual([]);
  });

  it("REQ-000-7 no Date.now() or argument-less new Date() outside lib/clock.ts", () => {
    const offenders = sourceFiles(SRC)
      .filter((f) => rel(f) !== "lib/clock.ts")
      .filter((f) => /Date\.now\s*\(|new\s+Date\s*\(\s*\)/.test(readFileSync(f, "utf8")));
    expect(offenders.map(rel)).toEqual([]);
  });

  it("REQ-040-25 no web storage, CloudStorage or X-Admin-Token in app code", () => {
    const offenders = sourceFiles(SRC).filter((f) =>
      /localStorage|sessionStorage|CloudStorage|X-Admin-Token/.test(
        readFileSync(f, "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, ""),
      ),
    );
    expect(offenders.map(rel)).toEqual([]);
  });
});
