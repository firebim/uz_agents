/**
 * Mini app flows that do not need React (040 REQ-040-2·4·8·10·11·19, DT-040-1~8).
 */
import { ApiError, type ApiClient } from "../api/client";
import { isUiKey, pickLanguage } from "../i18n";
import { isIsoDate } from "../lib/clock";
import type { TelegramPort } from "../telegram/port";
import type {
  ConfigResponse,
  Industry,
  Lang,
  MeResponse,
  Opportunity,
  ProfileInput,
} from "../types/contracts";
import { decideStartRoute, parseNoticeTarget, type StartRoute } from "./startRoute";

export type BootResult =
  /** DT-040-3·4, any 401: only `gate.open_in_telegram`. `config` keeps the demo banner. */
  | { kind: "gate"; config: ConfigResponse | null }
  /** DT-040-5: no business date, only `common.retry`. */
  | { kind: "retry" }
  | { kind: "ready"; config: ConfigResponse; me: MeResponse; route: StartRoute; lang: Lang };

export const isUnauthorized = (err: unknown) => err instanceof ApiError && err.status === 401;
export const isProfileRequired = (err: unknown) =>
  err instanceof ApiError && err.status === 409 && err.code === "profile_required";
export const isNotFound = (err: unknown) => err instanceof ApiError && err.status === 404;

/**
 * REQ-040-2: wrapper → `ready()`/`expand()` → `GET /config` → `GET /me` → deep link →
 * first screen. With no wrapper (DT-040-3) no request is made at all.
 */
export async function boot(port: TelegramPort | null, api: ApiClient | null, search: string): Promise<BootResult> {
  if (port === null || api === null) return { kind: "gate", config: null }; // DT-040-3
  port.ready();
  port.expand();

  let config: ConfigResponse;
  try {
    config = await api.getConfig();
  } catch {
    return { kind: "retry" }; // DT-040-5
  }
  // Defence in depth on top of the server's DT-000-7: a MockWebApp build pointed at a
  // non-demo API never sends `mock` auth.
  if (port.kind === "mock" && !config.demo_mode) return { kind: "gate", config };

  let me: MeResponse;
  try {
    me = await api.getMe();
  } catch (err) {
    if (isUnauthorized(err)) return { kind: "gate", config }; // REQ-040-4, DT-040-4
    return { kind: "retry" };
  }
  const target = parseNoticeTarget(search, port.startParam());
  const route = decideStartRoute(true, me, target);
  const lang = me.profile?.lang ?? pickLanguage(port.languageCode()); // REQ-040-8
  return { kind: "ready", config, me, route, lang };
}

/** 040 §3.1: `message_key` if it is a §3.4 key, else `error.generic`. */
export function errorKey(err: unknown): string {
  if (err instanceof ApiError && isUiKey(err.messageKey)) return err.messageKey;
  return "error.generic";
}

/** Replace one opportunity by notice id, keeping the server's order. */
export function replaceOpportunity(list: Opportunity[] | null, next: Opportunity): Opportunity[] | null {
  if (list === null) return null;
  return list.map((o) => (o.notice.id === next.notice.id ? next : o));
}

// ---- Profile form (REQ-040-9~11) ----

export const INDUSTRIES: readonly Industry[] = [
  "manufacturing",
  "construction",
  "agriculture",
  "fishery",
  "service",
];

export interface ProfileForm {
  year: string;
  month: string;
  expiryExact: string;
  industry: Industry | "";
  score: string;
  birthYear: string;
  selected: boolean;
  lang: Lang;
}

export type ProfileField = "registered_ym" | "expiry_date_exact" | "industry" | "eps_topik_score" | "birth_year" | "form";
export type FieldErrors = Partial<Record<ProfileField, string>>;

const yearOf = (today: string) => Number(today.slice(0, 4));
const monthOf = (today: string) => Number(today.slice(5, 7));
const pad2 = (n: number) => String(n).padStart(2, "0");

/** REQ-040-10 ([Q8]): years `today` − 4 … `today`. */
export function registeredYearOptions(today: string): number[] {
  const y = yearOf(today);
  return [y - 4, y - 3, y - 2, y - 1, y];
}

/** REQ-040-10: January … December, or … `today`'s month in `today`'s year. */
export function registeredMonthOptions(today: string, year: number): number[] {
  const last = year === yearOf(today) ? monthOf(today) : 12;
  return Array.from({ length: last }, (_, i) => i + 1);
}

export function formFromProfile(profile: ProfileInput | null, lang: Lang): ProfileForm {
  return {
    year: profile ? profile.registered_ym.slice(0, 4) : "",
    month: profile ? String(Number(profile.registered_ym.slice(5, 7))) : "",
    expiryExact: profile?.expiry_date_exact ?? "",
    industry: profile?.industry ?? "",
    score: profile?.eps_topik_score == null ? "" : String(profile.eps_topik_score),
    birthYear: profile?.birth_year == null ? "" : String(profile.birth_year),
    selected: profile?.selected ?? false,
    lang,
  };
}

const INT = /^[0-9]{1,4}$/;

/** REQ-040-10: client-side ranges. Out-of-range fields are not sent. */
export function validateProfileForm(
  form: ProfileForm,
  today: string,
): { ok: true; input: ProfileInput } | { ok: false; errors: FieldErrors } {
  const errors: FieldErrors = {};
  const invalid = "error.invalid_input";

  const year = Number(form.year);
  const month = Number(form.month);
  if (
    !registeredYearOptions(today).includes(year) ||
    !registeredMonthOptions(today, year).includes(month)
  ) {
    errors.registered_ym = invalid;
  }
  if (form.expiryExact !== "" && !isIsoDate(form.expiryExact)) errors.expiry_date_exact = invalid;
  if (form.industry === "") errors.industry = invalid;

  let score: number | null = null;
  if (form.score.trim() !== "") {
    score = INT.test(form.score.trim()) ? Number(form.score.trim()) : NaN;
    if (!(score >= 0 && score <= 200)) errors.eps_topik_score = invalid;
  }
  let birthYear: number | null = null;
  if (form.birthYear.trim() !== "") {
    birthYear = INT.test(form.birthYear.trim()) ? Number(form.birthYear.trim()) : NaN;
    if (!(birthYear >= 1900 && birthYear <= yearOf(today))) errors.birth_year = invalid;
  }
  if (Object.keys(errors).length > 0) return { ok: false, errors };

  return {
    ok: true,
    input: {
      registered_ym: `${year}-${pad2(month)}`,
      expiry_date_exact: form.expiryExact === "" ? null : form.expiryExact,
      industry: form.industry as Industry,
      eps_topik_score: score,
      birth_year: birthYear,
      selected: form.selected,
      lang: form.lang,
    },
  };
}

/** REQ-040-11: where a 422 from `PUT /me/profile` is shown. */
export function profileErrorFields(err: unknown): FieldErrors {
  if (err instanceof ApiError && err.status === 422) {
    if (err.code === "registration_in_future") return { registered_ym: "error.invalid_input" };
    if (err.code === "expiry_before_registration") return { expiry_date_exact: "error.invalid_input" };
    return { form: "error.invalid_input" };
  }
  return { form: errorKey(err) };
}
