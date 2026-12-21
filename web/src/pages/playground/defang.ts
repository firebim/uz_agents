/**
 * Text from a trace or an answer, made safe to read (060 REQ-060-19, V7).
 *
 * A trace repeats what visitors, notices and the LLM wrote, so a link in it may be somebody's
 * trap. `defang` returns plain text for a React text node, in which every web address has lost its
 * scheme (`hxxps://`), the official ones too. Where an address ends is the browser's decision
 * (`https://gov.uz'@evil.example` is a page of evil.example), so text is no place to tell good
 * ones from bad ones. The one link that opens is a card's own `source_url`, if `isAllowedUrl`.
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

/**
 * `http:` or `https:`, whatever comes after it: a browser also opens `https:/evil.example`,
 * `https:evil.example` and `https:\\evil.example`. It skips tabs and line breaks inside of the
 * scheme as well.
 */
const SCHEME = /h[\t\r\n]*t[\t\r\n]*t[\t\r\n]*p[\t\r\n]*(?:s[\t\r\n]*)?:/gi;

/** `text` with every `http:` as `hxxp:` and every `https:` as `hxxps:`. */
export function defang(text: string): string {
  return text.replace(SCHEME, (scheme) => scheme.toLowerCase().replaceAll("t", "x"));
}

/** Any value of a trace as defanged text. */
export function traceText(value: unknown): string {
  return defang(typeof value === "string" ? value : (JSON.stringify(value, null, 2) ?? String(value)));
}
