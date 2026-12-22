/**
 * Admin API client (050 §3.1). The browser admin screen authenticates only with the
 * Telegram initData header (`Authorization: tma …`, 000 REQ-000-10). The admin token header
 * is server-to-server only (000 REQ-000-16): it is never set here, and nothing is kept in web
 * storage. Only `Accept`, `Authorization` and `Content-Type` are ever sent.
 */
import { ApiError } from "../../api/client";
import type {
  AgentMetricsResponse,
  AgentRunSummary,
  ConfigResponse,
  DashboardResponse,
  DemoResetResult,
  ErrorResponse,
  JobAccepted,
  JobName,
  NoticeTrace,
  PipelineRunRequest,
} from "../../types/contracts";

export interface AdminApi {
  getDashboard(): Promise<DashboardResponse>;
  getTrace(noticeId: string): Promise<NoticeTrace>;
  putClock(date: string | null): Promise<ConfigResponse>;
  runJob(job: JobName, body?: PipelineRunRequest): Promise<JobAccepted>;
  resetDemo(): Promise<DemoResetResult>;
  /** The last 24 h (060 REQ-060-18). */
  fetchAgentMetrics(): Promise<AgentMetricsResponse>;
  /** The newest 20 runs, without any reference to a user (060 §3.1). */
  fetchAgentTraces(): Promise<AgentRunSummary[]>;
}

export interface AdminApiOptions {
  baseUrl: string;
  /** `TelegramPort.authHeader`. */
  authHeader: () => string;
  fetch?: typeof fetch;
}

export function createAdminApi(opts: AdminApiOptions): AdminApi {
  const doFetch = opts.fetch ?? ((input, init) => fetch(input, init));
  const base = opts.baseUrl.replace(/\/+$/, "");

  async function request<T>(method: "GET" | "PUT" | "POST", path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json", Authorization: opts.authHeader() };
    const init: RequestInit = { method, headers, credentials: "omit" };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let res: Response;
    try {
      res = await doFetch(`${base}${path}`, init);
    } catch {
      throw new ApiError(0, "network");
    }
    if (!res.ok) {
      let err: Partial<ErrorResponse> = {};
      try {
        err = (await res.json()) as Partial<ErrorResponse>;
      } catch {
        // Non-JSON error body: keep the status only.
      }
      throw new ApiError(res.status, typeof err.code === "string" ? err.code : `http_${res.status}`);
    }
    return (await res.json()) as T;
  }

  return {
    getDashboard: () => request<DashboardResponse>("GET", "/admin/dashboard"),
    getTrace: (id) => request<NoticeTrace>("GET", `/admin/notices/${encodeURIComponent(id)}/trace`),
    putClock: (date) => request<ConfigResponse>("PUT", "/admin/clock", { date }),
    runJob: (job, body) => request<JobAccepted>("POST", `/admin/jobs/${job}`, body),
    resetDemo: () => request<DemoResetResult>("POST", "/admin/demo/reset"),
    fetchAgentMetrics: () => request<AgentMetricsResponse>("GET", "/admin/agent/metrics?window_hours=24"),
    fetchAgentTraces: () => request<AgentRunSummary[]>("GET", "/admin/agent/traces?limit=20"),
  };
}

/** 403 `admin_forbidden` → the screen shows only `admin.forbidden` (REQ-050-15). */
export function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403;
}

export { ApiError };
