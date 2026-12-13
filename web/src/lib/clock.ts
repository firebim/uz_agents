/**
 * The only module in `web/src` allowed to use the `Date` API (000 REQ-000-7).
 *
 * The mini app never asks the browser for "today" (000 REQ-000-6, 040 REQ-040-5): the
 * business date is `ConfigResponse.today` and day counts (`days_left`, `days_to_expiry`)
 * come from the server. Only `snapshot_at` is converted, to Asia/Tashkent local time.
 */
import type { ConfigResponse } from "../types/contracts";

/** ISO calendar date `YYYY-MM-DD`, as sent by the API. */
export type IsoDate = string;

/** Business date the whole app uses (from `GET /config`). */
export interface BusinessClock {
  readonly today: IsoDate;
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;
/** Asia/Tashkent is UTC+5 all year (no DST). */
const TASHKENT_OFFSET_MS = 5 * 60 * 60 * 1000;

/** True if `value` is a real calendar date in `YYYY-MM-DD` form. */
export function isIsoDate(value: string): boolean {
  const m = ISO_DATE.exec(value);
  if (!m) return false;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const t = new Date(Date.UTC(y, mo - 1, d));
  return t.getUTCFullYear() === y && t.getUTCMonth() === mo - 1 && t.getUTCDate() === d;
}

/** Business clock from `GET /config` (000 REQ-000-6). */
export function businessClockFromConfig(config: Pick<ConfigResponse, "today">): BusinessClock {
  if (!isIsoDate(config.today)) throw new Error(`invalid business date: ${config.today}`);
  return { today: config.today };
}

const pad = (n: number) => String(n).padStart(2, "0");

/** `snapshot_at` (ISO date-time) as Asia/Tashkent `YYYY-MM-DD HH:mm` (000 DT-000-13·14). */
export function formatSnapshotAt(isoDateTime: string): string {
  const ms = Date.parse(isoDateTime);
  if (Number.isNaN(ms)) throw new Error(`invalid date-time: ${isoDateTime}`);
  const t = new Date(ms + TASHKENT_OFFSET_MS);
  return (
    `${t.getUTCFullYear()}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())} ` +
    `${pad(t.getUTCHours())}:${pad(t.getUTCMinutes())}`
  );
}
