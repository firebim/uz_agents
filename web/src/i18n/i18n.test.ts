import { describe, expect, it } from "vitest";
import en from "./en.json";
import ko from "./ko.json";
import ru from "./ru.json";
import uz from "./uz.json";
import { ADMIN_KEYS, createI18n, isUiKey, leafKeys, pickLanguage, UI_KEYS } from "./index";

const FILES = { uz, ru, ko, en } as Record<string, object>;
const valueAt = (tree: object, key: string): unknown =>
  key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], tree);

/** 000 REQ-000-23: union of user mini-app leaf keys (admin.* excluded) must stay <= 50. */
function keyLimitOk(files: object[]): boolean {
  const union = new Set(files.flatMap((f) => leafKeys(f)).filter((k) => !k.startsWith("admin.")));
  return union.size <= 50;
}

describe("i18n", () => {
  it("AC-000-5 i18n fallback to uz", () => {
    expect(valueAt(ru, "common.waking")).toBe("");
    const i18n = createI18n("ru");
    expect(i18n.t("common.waking")).toBe(valueAt(uz, "common.waking"));
    // uz → ko → key name (REQ-000-22).
    const bare = createI18n("en", {
      uz: { translation: { common: { save: "" } } },
      ru: { translation: {} },
      ko: { translation: ko },
      en: { translation: {} },
    });
    expect(bare.t("common.save")).toBe(valueAt(ko, "common.save"));
    expect(bare.t("no.such_key")).toBe("no.such_key");
  });

  it("AC-000-5 key budget: 040 §3.4 has exactly 43 keys, union <= 50, a 51st fails", () => {
    expect(UI_KEYS).toHaveLength(43);
    const userKeys = (file: object) => leafKeys(file).filter((k) => !k.startsWith("admin."));
    for (const [lang, file] of Object.entries(FILES)) expect(userKeys(file), lang).toEqual(UI_KEYS);
    expect(keyLimitOk(Object.values(FILES))).toBe(true);
    const extra = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`k${i}`, "x"]));
    expect(keyLimitOk([...Object.values(FILES), { extra }])).toBe(false);
    expect(keyLimitOk([...Object.values(FILES), { admin: extra }])).toBe(true);
  });

  it("REQ-000-23 uz and ko have every key with a non-empty value; ru/en keys exist", () => {
    for (const key of UI_KEYS) {
      expect(valueAt(ko, key), `ko ${key}`).toMatch(/\S/);
      expect(valueAt(uz, key), `uz ${key}`).toMatch(/\S/);
      expect(typeof valueAt(ru, key)).toBe("string");
      expect(typeof valueAt(en, key)).toBe("string");
    }
  });

  it("REQ-000-24 uz values are Latin only (no U+0400–U+04FF)", () => {
    const cyrillic = UI_KEYS.filter((k) => /[Ѐ-ӿ]/.test(String(valueAt(uz, k))));
    expect(cyrillic).toEqual([]);
  });

  it("040 §3.4 placeholders match ko in uz", () => {
    const holes = (s: string) => (s.match(/\{[a-z_]+\}/g) ?? []).sort();
    for (const key of UI_KEYS) expect(holes(String(valueAt(uz, key))), key).toEqual(holes(String(valueAt(ko, key))));
    expect(createI18n("ko").t("demo.clock_banner", { date: "2026-10-08" })).toBe("시연 기준일 2026-10-08");
  });

  it("REQ-000-21 first language from language_code", () => {
    expect(pickLanguage("en-US")).toBe("en");
    expect(pickLanguage("KO")).toBe("ko");
    expect(pickLanguage("de")).toBe("uz");
    expect(pickLanguage(null)).toBe("uz");
  });

  it("040 §3.1 only §3.4 keys are shown from ErrorResponse.message_key", () => {
    expect(isUiKey("error.generic")).toBe(true);
    expect(isUiKey("admin.secret")).toBe(false);
    expect(isUiKey(null)).toBe(false);
  });

  it("REQ-050-15 six admin.* keys, outside the 50-key budget and never a message_key", () => {
    expect(ADMIN_KEYS).toEqual([
      "admin.dashboard",
      "admin.trace",
      "admin.run",
      "admin.reset",
      "admin.confirm_reset",
      "admin.forbidden",
    ]);
    for (const [lang, file] of Object.entries(FILES)) {
      expect(leafKeys(file).filter((k) => k.startsWith("admin.")), lang).toEqual(ADMIN_KEYS);
    }
    for (const key of ADMIN_KEYS) {
      expect(valueAt(ko, key), `ko ${key}`).toMatch(/\S/);
      expect(valueAt(uz, key), `uz ${key}`).toMatch(/\S/);
      expect(String(valueAt(uz, key))).not.toMatch(/[Ѐ-ӿ]/);
      expect(isUiKey(key)).toBe(false);
    }
    expect(UI_KEYS.some((k) => k.startsWith("admin."))).toBe(false);
  });
});
