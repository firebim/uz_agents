/**
 * Fixed server responses for vitest (040 §5: "서버 응답은 고정한 픽스처다").
 * Persona A and the two 2026 notices follow `fixtures/expected/replay-2026-10-08.eligibility.json`.
 */
import type {
  ConditionResult,
  ConfigResponse,
  MeResponse,
  NoticeDetail,
  Opportunity,
  ProfileInput,
} from "../types/contracts";

export const API = "https://api.example";

export const config20261008: ConfigResponse = {
  today: "2026-10-08",
  clock_source: "admin",
  demo_mode: true,
  languages: ["uz", "ru", "ko", "en"],
};

export const profileA: ProfileInput = {
  registered_ym: "2025-02",
  expiry_date_exact: null,
  industry: "manufacturing",
  eps_topik_score: 85,
  birth_year: 1996,
  selected: false,
  lang: "uz",
};

export const meA: MeResponse = {
  profile: profileA,
  expiry: {
    expiry_month: "2027-02",
    expiry_earliest: "2027-02-01",
    expiry_latest: "2027-02-28",
    exact: false,
    days_to_expiry: 116,
  },
};

const SNAP_229236 = "2026-12-13T07:44:53Z";
const SNAP_231352 = "2026-12-13T07:44:55Z";

export const cond = (over: Partial<ConditionResult>): ConditionResult => ({
  condition_id: "c0000000000",
  type: "other",
  group: 1,
  result: "pass",
  code: null,
  threshold: null,
  user_value: null,
  inferred: false,
  evidence_quote: "quote",
  ...over,
});

export const shipbuildingA: Opportunity = {
  notice: {
    id: "govuz:229236",
    title: "Shipbuilding training",
    source_kind: "snapshot",
    source_url: "https://gov.uz/en/migration/news/view/229236",
    snapshot_at: SNAP_229236,
    published_on: "2026-10-06",
    open_on: null,
    deadline: "2026-10-23",
    phase: "open",
    days_left: 15,
  },
  eligibility: {
    status: "not_eligible",
    codes: ["already_registered", "validity_too_short"],
    conditions: [
      cond({
        condition_id: "c343b39489a",
        type: "registration_pending",
        result: "fail",
        code: "already_registered",
        user_value: "2025-02",
        evidence_quote:
          "Those who successfully passed the 2026 EPS-TOPIK test, submitted their documents for entry into the SPAS database, and are currently undergoing the approval process",
      }),
      cond({
        condition_id: "c9fff3f0155",
        type: "validity_after",
        result: "fail",
        code: "validity_too_short",
        threshold: "2027-08-05",
        user_value: "2027-02-01~2027-02-28",
        evidence_quote:
          "Those whose documents in the SPAS database remain valid for at least 6 months after February 5, 2027, meaning they are valid until August 2027",
      }),
      cond({
        condition_id: "c97d8b9018a",
        type: "min_score",
        group: 2,
        evidence_quote: "Those who scored 80 points or higher on the EPS-TOPIK examination for the manufacturing sector",
      }),
    ],
    rules_version: "r1",
    evaluated_on: "2026-10-08",
    input_hash: "h1",
  },
  on_list: null,
};

const switchConditions = (onList: ConditionResult["result"]): ConditionResult[] => [
  cond({
    condition_id: "cb2d9e90109",
    type: "on_list",
    result: onList,
    code: onList === "unknown" ? "on_list_unknown" : onList === "fail" ? "on_list_no" : null,
    user_value: onList === "fail" ? "no" : null,
    evidence_quote: "If your name is on the list and you wish to switch to the service sector",
  }),
  cond({
    condition_id: "c1e90da6688",
    type: "expiring_within_months",
    group: 2,
    inferred: true,
    evidence_quote: "whose registration validity period is approaching its end",
  }),
  cond({
    condition_id: "c75720a7196",
    type: "industry",
    group: 3,
    evidence_quote: "candidates registered in the manufacturing sector in the SPAS database",
  }),
];

export const industrySwitchA: Opportunity = {
  notice: {
    id: "govuz:231352",
    title: "Industry switch",
    source_kind: "snapshot",
    source_url: "https://gov.uz/en/migration/news/view/231352",
    snapshot_at: SNAP_231352,
    published_on: "2026-10-08",
    open_on: null,
    deadline: "2026-10-18",
    phase: "open",
    days_left: 10,
  },
  eligibility: {
    status: "needs_check",
    codes: ["on_list_unknown"],
    conditions: switchConditions("unknown"),
    rules_version: "r1",
    evaluated_on: "2026-10-08",
    input_hash: "h2",
  },
  on_list: null,
};

export const industrySwitchAYes: Opportunity = {
  ...industrySwitchA,
  eligibility: { ...industrySwitchA.eligibility, status: "eligible", codes: [], conditions: switchConditions("pass"), input_hash: "h3" },
  on_list: "yes",
};

const detailOf = (o: Opportunity, over: Partial<NoticeDetail> = {}): NoticeDetail => ({
  id: o.notice.id,
  title: o.notice.title,
  html_title: o.notice.title,
  source_kind: o.notice.source_kind,
  source_url: o.notice.source_url,
  snapshot_at: o.notice.snapshot_at,
  published_on: o.notice.published_on,
  open_on: o.notice.open_on,
  deadline: o.notice.deadline,
  deadline_may_change: false,
  conditions: [],
  documents: [],
  submit_where: null,
  calendar_url: `${API}/notices/${encodeURIComponent(o.notice.id)}/calendar.ics?lang=uz`,
  ...over,
});

export const industrySwitchDetail = detailOf(industrySwitchA, {
  documents: ["Passport copy"],
  submit_where: "Submit to the Agency office",
});
export const shipbuildingDetail = detailOf(shipbuildingA);

// ---- AC-040-5 (business date 2027-07-04) ----

export const config20270704: ConfigResponse = { ...config20261008, today: "2027-07-04" };

export const meKo: MeResponse = {
  profile: { ...profileA, registered_ym: "2025-09", lang: "ko" },
  expiry: {
    expiry_month: "2027-09",
    expiry_earliest: "2027-09-01",
    expiry_latest: "2027-09-30",
    exact: false,
    days_to_expiry: 59,
  },
};

export const DEMO_ID = "demo:welding-2027";
export const NEWS_LIST_URL = "https://gov.uz/en/migration/news";

export const demoWelding: Opportunity = {
  notice: {
    id: DEMO_ID,
    title: "[demo] Welding",
    source_kind: "demo_fixture",
    source_url: NEWS_LIST_URL,
    snapshot_at: null,
    published_on: "2027-07-04",
    open_on: "2027-07-04",
    deadline: "2027-07-14",
    phase: "open",
    days_left: 10,
  },
  eligibility: {
    status: "eligible",
    codes: [],
    conditions: [
      cond({ condition_id: "cd1", type: "min_score", evidence_quote: "80 points or higher" }),
      cond({ condition_id: "cd2", type: "industry", group: 2, evidence_quote: "manufacturing sector" }),
    ],
    rules_version: "r1",
    evaluated_on: "2027-07-04",
    input_hash: "h4",
  },
  on_list: null,
};
export const demoWeldingDetail = detailOf(demoWelding, {
  calendar_url: `${API}/notices/demo%3Awelding-2027/calendar.ics?lang=ko`,
});

export const industrySwitchClosed: Opportunity = {
  ...industrySwitchA,
  notice: { ...industrySwitchA.notice, phase: "closed", days_left: null },
};
export const industrySwitchClosedDetail = detailOf(industrySwitchClosed, { calendar_url: null });
