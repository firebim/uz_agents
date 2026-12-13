/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API origin (000 §3.5, required for builds). Public in the bundle. */
  readonly VITE_API_BASE_URL?: string;
  /** "true" enables MockWebApp outside Telegram (040 DT-040-2). */
  readonly VITE_ALLOW_MOCK_WEBAPP?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
