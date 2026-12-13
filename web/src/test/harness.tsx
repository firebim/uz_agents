/**
 * Test harness: a fake API server behind the real `createApiClient`, a fake
 * `window.Telegram.WebApp` behind the real `createRealPort`, and a tiny React renderer.
 * No real network call is ever made.
 */
import { act, type ReactElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createApiClient, type ApiClient } from "../api/client";
import { createI18n } from "../i18n";
import { createRealPort, type WebAppLike } from "../telegram/real";
import type { TelegramPort } from "../telegram/port";
import type { Lang } from "../types/contracts";
import { MiniApp } from "../app/MiniApp";
import { API } from "./fixtures";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// ---- fake server ----

export interface Call {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
}

export type Reply = { status: number; body: unknown };
export type Handler = Reply | ((call: Call) => Reply);

export const ok = (body: unknown): Reply => ({ status: 200, body });
export const err = (status: number, code: string, message_key = "error.generic"): Reply => ({
  status,
  body: { code, message_key },
});

/** Routes keyed by `"GET /path?query"`. A list is consumed one reply per call (last repeats). */
export function fakeServer(routes: Record<string, Handler | Handler[]>) {
  const calls: Call[] = [];
  const used = new Map<string, number>();
  const fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    if (!url.startsWith(API)) throw new Error(`unexpected URL ${url}`);
    const path = url.slice(API.length);
    const method = init?.method ?? "GET";
    const call: Call = {
      method,
      path,
      headers: { ...(init?.headers as Record<string, string>) },
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    const key = `${method} ${path}`;
    const route = routes[key];
    if (!route) return new Response(JSON.stringify({ code: "not_routed", message_key: "error.generic" }), { status: 599 });
    let handler: Handler;
    if (Array.isArray(route)) {
      const n = used.get(key) ?? 0;
      used.set(key, n + 1);
      handler = route[Math.min(n, route.length - 1)]!;
    } else {
      handler = route;
    }
    const reply = typeof handler === "function" ? handler(call) : handler;
    return new Response(JSON.stringify(reply.body), {
      status: reply.status,
      headers: { "Content-Type": "application/json" },
    });
  };
  const count = (key: string) => calls.filter((c) => `${c.method} ${c.path}` === key).length;
  return { fetch: fetch as typeof globalThis.fetch, calls, count };
}

export function apiFor(server: ReturnType<typeof fakeServer>, port: TelegramPort | null): ApiClient | null {
  if (!port) return null;
  return createApiClient({ baseUrl: API, authHeader: () => port.authHeader(), fetch: server.fetch });
}

// ---- fake Telegram ----

/** Numeric dotted-version comparison, like telegram-web-app.js. */
export function versionAtLeast(current: string, wanted: string): boolean {
  const a = current.split(".").map(Number);
  const b = wanted.split(".").map(Number);
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const x = a[i] ?? 0;
    const y = b[i] ?? 0;
    if (x !== y) return x > y;
  }
  return true;
}

export interface FakeWebAppOptions {
  version?: string;
  languageCode?: string;
  startParam?: string;
  /** Answers of successive `requestWriteAccess` prompts. */
  writeAccess?: boolean[];
  downloadAccepts?: boolean;
  downloadThrows?: boolean;
}

export function fakeWebApp(opts: FakeWebAppOptions = {}) {
  const version = opts.version ?? "8.0";
  const answers = [...(opts.writeAccess ?? [true])];
  const backHandlers = new Set<() => void>();
  const record = {
    ready: 0,
    expand: 0,
    backVisible: false,
    openLink: [] as string[],
    openTelegramLink: [] as string[],
    downloads: [] as { url: string; file_name: string }[],
    writeAccessPrompts: 0,
  };
  const webApp: WebAppLike = {
    initData: "query_id=AAA&user=%7B%22id%22%3A42%7D&hash=abc",
    initDataUnsafe: { user: { language_code: opts.languageCode ?? "uz" }, start_param: opts.startParam },
    version,
    themeParams: { bg_color: "#101010", text_color: "#fafafa" },
    colorScheme: "dark",
    ready: () => void record.ready++,
    expand: () => void record.expand++,
    onEvent: () => {},
    offEvent: () => {},
    BackButton: {
      show: () => void (record.backVisible = true),
      hide: () => void (record.backVisible = false),
      onClick: (cb) => void backHandlers.add(cb),
      offClick: (cb) => void backHandlers.delete(cb),
    },
    openLink: (url) => void record.openLink.push(url),
    openTelegramLink: (url) => void record.openTelegramLink.push(url),
    isVersionAtLeast: (v) => versionAtLeast(version, v),
    downloadFile: versionAtLeast(version, "8.0")
      ? (params, cb) => {
          if (opts.downloadThrows) throw new Error("WebAppMethodUnsupported");
          record.downloads.push(params);
          cb?.(opts.downloadAccepts ?? true);
        }
      : undefined,
    requestWriteAccess: (cb) => {
      record.writeAccessPrompts++;
      cb?.(answers.length > 1 ? answers.shift()! : (answers[0] ?? false));
    },
  };
  return {
    webApp,
    port: createRealPort(webApp),
    record,
    pressBack: () => backHandlers.forEach((h) => h()),
  };
}

// ---- React ----

export interface Mounted {
  container: HTMLElement;
  root: Root;
  unmount(): void;
}

export async function mount(el: ReactElement): Promise<Mounted> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(el);
  });
  await settle();
  let alive = true;
  return {
    container,
    root,
    unmount: () => {
      if (!alive) return;
      alive = false;
      act(() => root.unmount());
      container.remove();
    },
  };
}

/** Let pending promises and effects run. */
export async function settle(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 0));
    });
  }
}

export const byTestId = (root: ParentNode, id: string) => root.querySelector<HTMLElement>(`[data-testid="${id}"]`);
export const allByTestId = (root: ParentNode, id: string) =>
  Array.from(root.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`));

export async function click(el: Element | null): Promise<void> {
  if (!el) throw new Error("click: element not found");
  await act(async () => {
    (el as HTMLElement).click();
  });
  await settle();
}

/** Run a side effect (e.g. a Telegram BackButton press) inside act, then settle. */
export async function run(fn: () => void): Promise<void> {
  await act(async () => {
    fn();
  });
  await settle();
}

export async function changeValue(el: Element | null, value: string): Promise<void> {
  if (!el) throw new Error("changeValue: element not found");
  const isSelect = el instanceof HTMLSelectElement;
  const proto = isSelect ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  await act(async () => {
    Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
    el.dispatchEvent(new Event(isSelect ? "change" : "input", { bubbles: true }));
  });
}

export async function submit(form: Element | null): Promise<void> {
  if (!form) throw new Error("submit: form not found");
  await act(async () => {
    form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  });
  await settle();
}

/** Render the whole mini app against a fake server. */
export async function renderMiniApp(opts: {
  port: TelegramPort | null;
  server: ReturnType<typeof fakeServer>;
  search?: string;
  lang?: Lang;
  waits?: number[];
}) {
  const i18n = createI18n(opts.lang ?? "uz");
  const waits = opts.waits ?? [];
  const mounted = await mount(
    <MiniApp
      port={opts.port}
      api={apiFor(opts.server, opts.port)}
      search={opts.search ?? ""}
      i18n={i18n}
      wait={async (ms) => {
        waits.push(ms);
      }}
    />,
  );
  return { ...mounted, i18n, waits };
}
