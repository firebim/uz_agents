import type { ConfigEnv, UserConfig } from "vite";
import { afterEach, describe, expect, it, vi } from "vitest";
import viteConfig, { REQUIRED_BUILD_ENV, missingBuildEnv } from "../../vite.config";

const resolve = viteConfig as unknown as (env: ConfigEnv) => UserConfig;
const build: ConfigEnv = { command: "build", mode: "production", isSsrBuild: false, isPreview: false };
const serve: ConfigEnv = { command: "serve", mode: "development", isSsrBuild: false, isPreview: false };

afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("REQ-000-27 mini app build env", () => {
  it("REQ-000-27 VITE_API_BASE_URL is the required web build variable", () => {
    expect(REQUIRED_BUILD_ENV).toEqual(["VITE_API_BASE_URL"]);
  });

  it("REQ-000-27 missing, empty or blank VITE_API_BASE_URL fails the build", () => {
    expect(missingBuildEnv("build", {})).toEqual(["VITE_API_BASE_URL"]);
    expect(missingBuildEnv("build", { VITE_API_BASE_URL: "" })).toEqual(["VITE_API_BASE_URL"]);
    expect(missingBuildEnv("build", { VITE_API_BASE_URL: "  \t" })).toEqual(["VITE_API_BASE_URL"]);
    expect(missingBuildEnv("build", { VITE_API_BASE_URL: "https://api.example.com" })).toEqual([]);
  });

  it("REQ-000-27 dev server, preview and vitest (serve) never fail on it", () => {
    expect(missingBuildEnv("serve", {})).toEqual([]);
    vi.stubEnv("VITE_API_BASE_URL", "");
    expect(() => resolve(serve)).not.toThrow();
  });

  it("REQ-000-27 vite build without the variable throws and logs the name only", () => {
    vi.stubEnv("VITE_API_BASE_URL", " ");
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => resolve(build)).toThrow("missing required build env: VITE_API_BASE_URL");
    expect(log).toHaveBeenCalledWith("[config_error] missing required build env: VITE_API_BASE_URL");
  });

  it("REQ-000-27 vite build with the variable resolves, and the value is never logged", () => {
    const value = "https://api.example.com";
    vi.stubEnv("VITE_API_BASE_URL", value);
    const log = vi.spyOn(console, "error").mockImplementation(() => {});
    const config = resolve(build);
    expect(config.plugins?.length).toBeGreaterThan(0);
    expect(log).not.toHaveBeenCalled();
    vi.stubEnv("VITE_API_BASE_URL", "");
    expect(() => resolve(build)).toThrow();
    expect(JSON.stringify(log.mock.calls)).not.toContain(value);
  });
});
