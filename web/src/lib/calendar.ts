/**
 * Calendar and bot write access (040 DT-040-30~37, 030 §3.1).
 *
 * There is no `PUT /me/write-access`: after `requestWriteAccess` the server learns the
 * new state from the `write_access_allowed` webhook, which can lag, hence the single
 * re-check 2 s later (030 Q7).
 */
import { ApiError, type ApiClient } from "../api/client";
import { icsFileName } from "../app/startRoute";
import type { TelegramPort } from "../telegram/port";
import type { NotifyStatus } from "../types/contracts";

export type Sleep = (ms: number) => Promise<void>;
export const sleep: Sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Delay before the one extra check when the webhook may not have arrived yet. */
export const WEBHOOK_LAG_MS = 2_000;

const WRITE_ACCESS_MIN = "6.9";
const DOWNLOAD_FILE_MIN = "8.0";

function askWriteAccess(port: TelegramPort): Promise<boolean> {
  return new Promise((resolve) => {
    try {
      port.requestWriteAccess((allowed) => resolve(allowed === true));
    } catch {
      resolve(false);
    }
  });
}

/** 401 must reach the caller (REQ-040-4 gate); everything else is handled here. */
function rethrowUnauthorized(err: unknown): void {
  if (err instanceof ApiError && err.status === 401) throw err;
}

const isWriteAccessRequired = (err: unknown) =>
  err instanceof ApiError && err.status === 409 && err.code === "write_access_required";

/** DT-040-30~32: ask once after a successful onboarding save, whatever the answer. */
export async function askWriteAccessAfterOnboarding(port: TelegramPort, api: ApiClient): Promise<void> {
  if (port.kind !== "real") return; // DT-040-32
  if (!port.isVersionAtLeast(WRITE_ACCESS_MIN)) return; // DT-040-31
  let notify: NotifyStatus | null = null;
  try {
    notify = await api.getNotify();
  } catch (err) {
    rethrowUnauthorized(err);
  }
  if (notify?.dm_allowed === true) return; // DT-040-31
  await askWriteAccess(port); // DT-040-30
}

/** DT-040-33: show `notify.enable` only on RealWebApp 6.9+ while `dm_allowed` is not `true`. */
export function showNotifyButton(port: TelegramPort, notify: NotifyStatus | null): boolean {
  return (
    port.kind === "real" &&
    port.isVersionAtLeast(WRITE_ACCESS_MIN) &&
    notify !== null &&
    notify.dm_allowed !== true
  );
}

/**
 * DT-040-33 button: `requestWriteAccess` → if `true`, re-read `GET /me/notify`, and once
 * more after 2 s if it is still not `true`. Returns the latest status, or `null` if the
 * user declined (the button stays).
 */
export async function enableNotify(
  port: TelegramPort,
  api: ApiClient,
  wait: Sleep = sleep,
): Promise<NotifyStatus | null> {
  if (!(await askWriteAccess(port))) return null;
  let status = await api.getNotify();
  if (status.dm_allowed !== true) {
    await wait(WEBHOOK_LAG_MS);
    status = await api.getNotify();
  }
  return status;
}

/**
 * Result shown under the calendar button: `downloaded`/`opened` show nothing,
 * `sent` shows `notice.calendar_sent`, `error` shows `error.generic`.
 */
export type CalendarOutcome = "downloaded" | "opened" | "sent" | "error";

export interface CalendarRequest {
  port: TelegramPort;
  api: ApiClient;
  noticeId: string;
  calendarUrl: string;
  wait?: Sleep;
}

/** DT-040-34~37: `downloadFile`, falling back to bot `sendDocument`. */
export async function addToCalendar(req: CalendarRequest): Promise<CalendarOutcome> {
  const { port, noticeId, calendarUrl } = req;
  if (port.kind === "mock") {
    port.openLink(calendarUrl); // DT-040-37
    return "opened";
  }
  const download = port.downloadFile;
  if (port.isVersionAtLeast(DOWNLOAD_FILE_MIN) && typeof download === "function") {
    try {
      // DT-040-34: both `true` and `false` (user declined) end the flow.
      await new Promise<void>((resolve, reject) => {
        try {
          download({ url: calendarUrl, file_name: icsFileName(noticeId) }, () => resolve());
        } catch (err) {
          reject(err);
        }
      });
      return "downloaded";
    } catch {
      // DT-040-35: downloadFile threw → bot fallback.
    }
  }
  return sendViaBot(req);
}

async function trySend(api: ApiClient, noticeId: string): Promise<"sent" | "write_access" | "error"> {
  try {
    await api.sendCalendar(noticeId);
    return "sent";
  } catch (err) {
    rethrowUnauthorized(err);
    return isWriteAccessRequired(err) ? "write_access" : "error";
  }
}

/** DT-040-35·36. */
async function sendViaBot({ port, api, noticeId, wait = sleep }: CalendarRequest): Promise<CalendarOutcome> {
  const first = await trySend(api, noticeId);
  if (first !== "write_access") return first; // 200 or 404/429/502 → error.generic
  if (!port.isVersionAtLeast(WRITE_ACCESS_MIN)) return "error";
  if (!(await askWriteAccess(port))) return "error";
  const second = await trySend(api, noticeId);
  if (second !== "write_access") return second;
  await wait(WEBHOOK_LAG_MS);
  const third = await trySend(api, noticeId);
  return third === "sent" ? "sent" : "error";
}
