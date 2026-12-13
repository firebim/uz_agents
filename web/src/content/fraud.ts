/**
 * Fraud response constants (040 §3.5, REQ-040-24). Checked against v4 [13]·[16]·[23] on
 * 2026-12-04; re-check links and call-centre hours before the demo (040 Q5·Q6).
 *
 * Quotes stay in the original English, unchanged (constitution 2). Everything else here
 * is a language-neutral token (URL, handle, phone number, hours).
 */
export const FRAUD = {
  quotes: [
    "No third parties are involved in this process.",
    "Individuals who demand money and promise to assist with selection are fraudsters.",
  ],
  sourceUrl: "https://gov.uz/en/migration/news/view/121707",
  anticorruption: {
    telegramHandle: "@anticor_migrationbot",
    telegramUrl: "https://t.me/anticor_migrationbot",
    email: "anticorruption@migration.uz",
  },
  callCenter: {
    number: "1282",
    hours: "Mon–Fri 09:00–13:00, 14:00–18:00",
    contactsUrl: "https://gov.uz/en/migration/contacts",
  },
  licensedAgenciesUrl: "https://gov.uz/en/migration/activity_page/xususiy-bandlik-agentliklari_",
} as const;
