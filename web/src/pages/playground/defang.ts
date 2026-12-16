/**
 * Text from a trace or an answer, made safe to read (060 REQ-060-19, V7).
 *
 * A trace repeats what visitors, notices and the LLM wrote, so a link in it may be somebody's
 * trap. Everything here returns plain text for a React text node. A URL outside of the official
 * sites loses its scheme (`hxxps://`), so that neither a click nor a pasted line opens it.
 */

/** Official sites of the agency (constitution 4). Their subdomains count too. */
export const ALLOWED_HOSTS = ["gov.uz", "migration.uz"] as const;

/** Whether `url` is an `https` page of an allowed site and nothing that only looks like one. */
export function isAllowedUrl(url: string): boolean {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  // `https://gov.uz@evil.example/` has the host evil.example and the user "gov.uz".
  if (parsed.protocol !== "https:" || parsed.username || parsed.password || parsed.port) return false;
  return ALLOWED_HOSTS.some((host) => parsed.hostname === host || parsed.hostname.endsWith(`.${host}`));
}

const URL_IN_TEXT = /https?:\/\/[^\s<>"'`]*/gi;
const SCHEME = /http(s?):\/\//gi;

const breakSchemes = (text: string) => text.replace(SCHEME, (_all, s: string) => `hxxp${s.toLowerCase()}://`);

/** `text` with every URL outside of {@link ALLOWED_HOSTS} as `hxxp://…` or `hxxps://…`. */
export function defang(text: string): string {
  return text.replace(URL_IN_TEXT, (url) => {
    if (!isAllowedUrl(url)) return breakSchemes(url);
    // An allowed address can carry another one: `https://gov.uz/?next=https://evil.example`.
    const start = url.indexOf("://") + 3;
    return url.slice(0, start) + breakSchemes(url.slice(start));
  });
}

/** Any value of a trace as defanged text. */
export function traceText(value: unknown): string {
  return defang(typeof value === "string" ? value : (JSON.stringify(value, null, 2) ?? String(value)));
}
