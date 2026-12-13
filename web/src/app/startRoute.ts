/**
 * First screen and notice deep link (040 DT-040-5~8, DT-040-38~40, 030 §3.1).
 *
 * Pure functions only: the caller passes `location.search` and `TelegramPort.startParam()`.
 */
import type { MeResponse } from "../types/contracts";

/** 040 §2.2: `govuz:<n>`, `tme:<n>` or `demo:<slug>` ([Q1]). */
const NOTICE_ID = /^(?:(?:govuz|tme):[0-9]{1,20}|demo:[A-Za-z0-9_-]{1,40})$/;

export function isNoticeId(value: string): boolean {
  return NOTICE_ID.test(value);
}

/** Unpadded base64url only: `=`, `+`, `/` (or anything else) make it invalid. */
const BASE64URL = /^[A-Za-z0-9_-]+$/;

/** Decode unpadded base64url to a UTF-8 string, or `null` if it is not one. */
export function decodeBase64Url(value: string): string | null {
  if (!BASE64URL.test(value) || value.length % 4 === 1) return null;
  const b64 = value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (value.length % 4)) % 4);
  let binary: string;
  try {
    binary = atob(b64);
  } catch {
    return null;
  }
  const bytes = Uint8Array.from(binary, (c) => c.charCodeAt(0));
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    return null;
  }
}

/** Encode a notice id as the channel `startapp` value `n-{base64url, no padding}`. */
export function encodeStartParam(noticeId: string): string {
  const bytes = new TextEncoder().encode(noticeId);
  const b64 = btoa(String.fromCharCode(...bytes));
  return `n-${b64.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")}`;
}

/**
 * Notice targeted by the bot (DT-040-38~40). `?notice=` wins over `start_param`.
 * `URLSearchParams` does the URL decoding of `?notice=`.
 */
export function parseNoticeTarget(search: string, startParam: string | null): string | null {
  const fromQuery = new URLSearchParams(search).get("notice");
  if (fromQuery && isNoticeId(fromQuery)) return fromQuery; // DT-040-38
  if (startParam && startParam.startsWith("n-")) {
    const decoded = decodeBase64Url(startParam.slice(2));
    if (decoded !== null && isNoticeId(decoded)) return decoded; // DT-040-39
  }
  return null; // DT-040-40
}

export type StartRoute =
  | { screen: "retry" }
  | { screen: "onboarding"; then: string | null }
  | { screen: "notice"; noticeId: string }
  | { screen: "home" };

/** DT-040-5~8. `config: null` = `GET /config` failed (and `/me` was never called). */
export function decideStartRoute(
  configOk: boolean,
  me: MeResponse | null,
  target: string | null,
): StartRoute {
  if (!configOk || me === null) return { screen: "retry" }; // DT-040-5
  if (me.profile === null) return { screen: "onboarding", then: target }; // DT-040-6
  if (target !== null) return { screen: "notice", noticeId: target }; // DT-040-7
  return { screen: "home" }; // DT-040-8
}

/** `.ics` file name: notice id with only `[A-Za-z0-9-]` kept (030 DT-030-42). */
export function icsFileName(noticeId: string): string {
  return `${noticeId.replace(/[^A-Za-z0-9-]/g, "")}.ics`;
}
