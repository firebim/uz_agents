import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

/** `web build` column of 000 §3.5 marked ● (required). */
export const REQUIRED_BUILD_ENV = ["VITE_API_BASE_URL"] as const;

/**
 * Names of required build variables that are missing, empty or whitespace-only
 * (000 REQ-000-27). Only `vite build` needs them: dev, preview and vitest do not.
 */
export function missingBuildEnv(
  command: "build" | "serve",
  env: Readonly<Record<string, string | undefined>>,
): string[] {
  if (command !== "build") return [];
  return REQUIRED_BUILD_ENV.filter((name) => !(env[name] ?? "").trim());
}

export default defineConfig(({ command, mode }) => {
  // `loadEnv` merges `.env*` files and `process.env` (process.env wins), VITE_ only.
  const missing = missingBuildEnv(command, loadEnv(mode, import.meta.dirname, "VITE_"));
  if (missing.length > 0) {
    // Names only, never values (REQ-000-26·27).
    const message = `missing required build env: ${missing.join(", ")}`;
    console.error(`[config_error] ${message}`);
    throw new Error(message);
  }
  return {
    plugins: [react(), tailwindcss()],
    test: {
      environment: "jsdom",
      include: ["src/**/*.test.{ts,tsx}"],
    },
  };
});
