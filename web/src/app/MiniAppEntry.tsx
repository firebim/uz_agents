/** Browser entry of the user mini app: picks the Telegram wrapper and builds the API client. */
import { useEffect, useState } from "react";
import { API_BASE_URL, createApiClient, type ApiClient, type SlowState } from "../api/client";
import { initI18n } from "../i18n";
import { selectBrowserPort } from "../telegram/select";
import type { TelegramPort } from "../telegram/port";
import { MiniApp } from "./MiniApp";

interface Deps {
  port: TelegramPort | null;
  api: ApiClient | null;
  subscribeSlow: (cb: (state: SlowState) => void) => () => void;
}

function buildDeps(port: TelegramPort | null): Deps {
  const listeners = new Set<(state: SlowState) => void>();
  // DT-040-3: no wrapper → no API client, so no request can be made.
  const api = port
    ? createApiClient({
        baseUrl: API_BASE_URL,
        authHeader: () => port.authHeader(),
        onSlowChange: (state) => listeners.forEach((l) => l(state)),
      })
    : null;
  return {
    port,
    api,
    subscribeSlow: (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
  };
}

export function MiniAppEntry() {
  const [deps, setDeps] = useState<Deps | null>(null);
  useEffect(() => {
    selectBrowserPort().then(
      (port) => setDeps(buildDeps(port)),
      () => setDeps(buildDeps(null)),
    );
  }, []);
  if (!deps) return null;
  return <MiniApp {...deps} search={window.location.search} i18n={initI18n()} />;
}
