/**
 * API client for the mini app (040 §3.1).
 *
 * - Base URL is `VITE_API_BASE_URL` (000 §3.5).
 * - Every authenticated request carries `Authorization` from the Telegram wrapper
 *   (`tma <initData>` / `mock <id>`, REQ-040-3). The user id never goes into path,
 *   query or body.
 * - Only `Accept`, `Authorization` and `Content-Type` are ever sent. `X-Admin-Token` is
 *   server-to-server only (000 REQ-000-16) and is never set here.
 * - REQ-040-23 / REQ-000-15 (10 s `common.waking`, 90 s `common.retry`) is applied to
 *   every request here, in one place.
 */
import type {
  CalendarSendResult,
  ConfigResponse,
  ErrorResponse,
  MeResponse,
  NoticeDetail,
  NotifyStatus,
  OnList,
  Opportunity,
  ProfileInput,
} from "../types/contracts";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly messageKey: string | null;

  constructor(status: number, code: string, messageKey: string | null = null) {
    super(`${status} ${code}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.messageKey = messageKey;
  }
}

/** `ok`: nothing slow. `waking`: a request passed 10 s. `retry`: a request hit 90 s. */
export type SlowState = "ok" | "waking" | "retry";

export interface Timers {
  set(fn: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

const defaultTimers: Timers = {
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
};

export interface ApiClientOptions {
  baseUrl: string;
  /** `TelegramPort.authHeader`; `null` = no wrapper (no authenticated calls possible). */
  authHeader: (() => string) | null;
  fetch?: typeof fetch;
  timers?: Timers;
  onSlowChange?: (state: SlowState) => void;
  wakingMs?: number;
  giveUpMs?: number;
}

export interface ApiClient {
  getConfig(): Promise<ConfigResponse>;
  getMe(): Promise<MeResponse>;
  putProfile(input: ProfileInput): Promise<MeResponse>;
  getOpportunities(includeClosed?: boolean): Promise<Opportunity[]>;
  putSelfReport(noticeId: string, onList: OnList | null): Promise<Opportunity>;
  getNotice(noticeId: string): Promise<NoticeDetail>;
  sendCalendar(noticeId: string): Promise<CalendarSendResult>;
  getNotify(): Promise<NotifyStatus>;
  /** Clear the `retry` state after the user pressed retry. */
  resetSlow(): void;
}

interface RequestOptions {
  auth: boolean;
  body?: unknown;
}

export function createApiClient(opts: ApiClientOptions): ApiClient {
  const doFetch = opts.fetch ?? ((input, init) => fetch(input, init));
  const timers = opts.timers ?? defaultTimers;
  const wakingMs = opts.wakingMs ?? 10_000;
  const giveUpMs = opts.giveUpMs ?? 90_000;
  const base = opts.baseUrl.replace(/\/+$/, "");

  const waking = new Set<number>();
  let timedOut = false;
  let nextId = 0;
  let last: SlowState = "ok";
  const publish = () => {
    const state: SlowState = timedOut ? "retry" : waking.size > 0 ? "waking" : "ok";
    if (state !== last) {
      last = state;
      opts.onSlowChange?.(state);
    }
  };

  async function request<T>(method: "GET" | "PUT" | "POST", path: string, ro: RequestOptions): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (ro.auth) {
      if (!opts.authHeader) throw new ApiError(401, "auth_missing");
      headers.Authorization = opts.authHeader();
    }
    const init: RequestInit = { method, headers, credentials: "omit" };
    if (ro.body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(ro.body);
    }

    const id = nextId++;
    const controller = typeof AbortController === "undefined" ? null : new AbortController();
    if (controller) init.signal = controller.signal;
    let gaveUp = false;
    const wakeTimer = timers.set(() => {
      waking.add(id);
      publish();
    }, wakingMs);
    const giveUpTimer = timers.set(() => {
      gaveUp = true;
      timedOut = true;
      waking.delete(id);
      publish();
      controller?.abort();
    }, giveUpMs);
    const settle = () => {
      timers.clear(wakeTimer);
      timers.clear(giveUpTimer);
      waking.delete(id);
      publish();
    };

    let res: Response;
    try {
      res = await doFetch(`${base}${path}`, init);
    } catch {
      settle();
      throw new ApiError(0, gaveUp ? "timeout" : "network");
    }
    settle();
    if (gaveUp) throw new ApiError(0, "timeout");

    if (!res.ok) {
      let err: Partial<ErrorResponse> = {};
      try {
        err = (await res.json()) as Partial<ErrorResponse>;
      } catch {
        // Non-JSON error body: keep the status only.
      }
      throw new ApiError(
        res.status,
        typeof err.code === "string" ? err.code : `http_${res.status}`,
        typeof err.message_key === "string" ? err.message_key : null,
      );
    }
    return (await res.json()) as T;
  }

  const noticePath = (id: string) => `/notices/${encodeURIComponent(id)}`;
  const meNoticePath = (id: string) => `/me/notices/${encodeURIComponent(id)}`;

  return {
    getConfig: () => request<ConfigResponse>("GET", "/config", { auth: false }),
    getMe: () => request<MeResponse>("GET", "/me", { auth: true }),
    putProfile: (input) => request<MeResponse>("PUT", "/me/profile", { auth: true, body: input }),
    getOpportunities: (includeClosed = false) =>
      request<Opportunity[]>(
        "GET",
        includeClosed ? "/opportunities?include_closed=true" : "/opportunities",
        { auth: true },
      ),
    putSelfReport: (noticeId, onList) =>
      request<Opportunity>("PUT", `${meNoticePath(noticeId)}/self-report`, {
        auth: true,
        body: { on_list: onList },
      }),
    getNotice: (noticeId) => request<NoticeDetail>("GET", noticePath(noticeId), { auth: true }),
    sendCalendar: (noticeId) =>
      request<CalendarSendResult>("POST", `${meNoticePath(noticeId)}/calendar/send`, { auth: true }),
    getNotify: () => request<NotifyStatus>("GET", "/me/notify", { auth: true }),
    resetSlow: () => {
      timedOut = false;
      publish();
    },
  };
}

/** `VITE_API_BASE_URL` (empty string = same origin, for local dev proxies). */
export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";
