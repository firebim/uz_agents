/**
 * Public Playground (060 REQ-060-15·19, AC-060-6, V7). The server is a fake one behind the real
 * client. What it returns here is hostile on purpose.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { isPlaygroundPath, resolveRoute } from "../../App";
import { allByTestId, byTestId, changeValue, click, err, fakeServer, mount, ok, settle, submit } from "../../test/harness";
import type { Mounted, Reply } from "../../test/harness";
import { API } from "../../test/fixtures";
import type {
  AgentCard,
  AgentStep,
  PlaygroundChatRequest,
  PlaygroundChatResponse,
} from "../../types/contracts";
import { defang, isAllowedUrl, traceText } from "./defang";
import { PlaygroundApp } from "./PlaygroundApp";
import { createPlaygroundApi, newSessionId } from "./playgroundApi";
import { LANGS, PERSONA_IDS, SAMPLES, STRINGS } from "./strings";

const CHAT = "POST /playground/chat";
const XSS = `<img src=x onerror="window.__pwned=1"><script>window.__pwned=1</script>`;
const EVIL = "https://evil.example/pay?x=1";
const OFFICIAL = "https://gov.uz/oz/migration/news";

const step = (over: Partial<AgentStep>): AgentStep => ({
  seq: 0,
  round_seq: 0,
  kind: "guard",
  name: "input_guard",
  status: "ok",
  duration_ms: 2,
  attrs: {},
  payload: null,
  ...over,
});

const card = (over: Partial<AgentCard> = {}): AgentCard => ({
  kind: "notice",
  lang: "ko",
  source_label: "[DEMO]",
  source_url: OFFICIAL,
  lines: ["용접 공지", "마감 2027-07-20"],
  calendar_proposal: null,
  no_brokerage: "대행하지 않습니다",
  demo_clock: "2027-07-04",
  ...over,
});

const STEPS: AgentStep[] = [
  step({ attrs: { "app.persona_id": "D" }, payload: { text: "질문 [PASSPORT]" } }),
  step({ seq: 1, round_seq: 1, kind: "llm", name: "agent", duration_ms: 800, attrs: { "gen_ai.usage.input_tokens": 1200 } }),
  step({ seq: 2, round_seq: 1, kind: "tool", name: "get_my_profile", duration_ms: 5, payload: { arguments: {}, result: {} } }),
  step({ seq: 3, round_seq: 1, kind: "tool", name: "get_notice_detail", status: "blocked", attrs: { "error.type": "blocked_provenance" } }),
  step({ seq: 4, round_seq: 2, name: "output_guard", status: "blocked" }),
];

function answer(over: Partial<PlaygroundChatResponse["reply"]> = {}, steps = STEPS, flags = ["pii_passport"]) {
  const trace_id = over.trace_id ?? "trace-1";
  const body: PlaygroundChatResponse = {
    reply: {
      trace_id,
      status: "ok",
      lang: "ko",
      answer_type: "general",
      commentary: "카드를 확인하세요.",
      asked_slots: [],
      cards: [card()],
      ...over,
    },
    trace: {
      run: {
        trace_id,
        started_at: "2027-07-04T03:00:00Z",
        mode: "playground",
        channel: "playground",
        business_date: "2027-07-04",
        lang: "ko",
        model: "qwen-test",
        prompt_version: "chat-v0+guard-v1",
        status: over.status ?? "ok",
        answer_type: "general",
        guard_flags: flags,
        error_code: null,
        total_ms: 1234,
        usage: { input_tokens: 1200, output_tokens: 34, cached_tokens: 1000, llm_ms: 800, tool_ms: 5, guard_ms: 3 },
      },
      steps,
    },
  };
  return body;
}

let mounted: Mounted | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  vi.restoreAllMocks();
});

async function open(...replies: Reply[]) {
  const server = fakeServer({ [CHAT]: replies.length ? replies : [ok(answer())] });
  mounted = await mount(<PlaygroundApp api={createPlaygroundApi({ baseUrl: `${API}/`, fetch: server.fetch })} />);
  const root = mounted.container;
  const sent = () => server.calls.map((call) => call.body as PlaygroundChatRequest);
  const ask = async (text: string) => {
    await changeValue(byTestId(root, "message"), text);
    await submit(byTestId(root, "composer"));
  };
  return { root, server, sent, ask };
}

describe("AC-060-6 playground trace viewer", () => {
  it("AC-060-6 shows rounds, guard flags, tool calls, latency, tokens and payloads", async () => {
    const { root, ask } = await open();
    expect(byTestId(root, "trace-empty")).not.toBeNull();
    await ask("질문");
    const run = byTestId(root, "trace-run")!.textContent!;
    for (const part of ["1234 ms", "800 / 5 / 3 ms", "1200 / 34 / 1000", "qwen-test", "chat-v0+guard-v1", "trace-1"]) {
      expect(run).toContain(part);
    }
    expect(byTestId(root, "trace-flags")!.textContent).toBe("pii_passport");
    const rounds = allByTestId(root, "trace-round").map((round) => allByTestId(round, "trace-step").length);
    expect(rounds).toEqual([1, 3, 1]);
    const steps = allByTestId(root, "trace-step").map((s) => s.textContent!);
    expect(steps[1]).toContain("gen_ai.usage.input_tokens: 1200");
    expect(steps[2]).toContain("get_my_profile");
    expect(steps[3]).toContain("blocked_provenance");
    expect(allByTestId(root, "trace-payload")[0]!.textContent).toContain("질문 [PASSPORT]");
  });

  it("AC-060-6 REQ-060-19 hostile text stays text everywhere", async () => {
    const hostile = `${XSS} ${EVIL}`;
    const steps = [
      step({ name: hostile, attrs: { [hostile]: hostile, list: [hostile] }, payload: { [hostile]: [hostile] } }),
    ];
    const cards = [card({ lines: [hostile, hostile], source_label: hostile, source_url: EVIL, no_brokerage: hostile })];
    const { root, ask } = await open(ok(answer({ commentary: hostile, cards, trace_id: hostile }, steps, [hostile])));
    await ask(hostile);
    for (const tag of ["img", "script", "iframe", "a"]) expect(root.querySelector(tag), tag).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
    const shown = root.textContent!;
    expect(shown).toContain("<script>window.__pwned=1</script>");
    expect(shown).toContain("hxxps://evil.example/pay?x=1");
    expect(shown).not.toContain("https://");
  });

  it("REQ-060-19 an earlier answer's trace can be opened again", async () => {
    const { root, ask } = await open(ok(answer({ trace_id: "trace-1" })), ok(answer({ trace_id: "trace-2" })));
    await ask("하나");
    await ask("둘");
    expect(byTestId(root, "trace-run")!.textContent).toContain("trace-2");
    await click(allByTestId(root, "show-trace")[0]!);
    expect(byTestId(root, "trace-run")!.textContent).toContain("trace-1");
  });
});

describe("AC-060-6 URL defang", () => {
  it.each([
    ["AC-060-6 official", OFFICIAL, "hxxps://gov.uz/oz/migration/news"],
    ["AC-060-6 official subdomain", "https://my.migration.uz/a", "hxxps://my.migration.uz/a"],
    ["AC-060-6 other site", EVIL, "hxxps://evil.example/pay?x=1"],
    ["AC-060-6 http", "http://evil.example", "hxxp://evil.example"],
    ["AC-060-6 http of an official site", "http://gov.uz/", "hxxp://gov.uz/"],
    ["AC-060-6 upper case", "HTTPS://EVIL.example", "hxxps://EVIL.example"],
    ["AC-060-6 suffix", "https://gov.uz.evil.example/", "hxxps://gov.uz.evil.example/"],
    ["AC-060-6 prefix", "https://notgov.uz/", "hxxps://notgov.uz/"],
    ["AC-060-6 user part", "https://gov.uz@evil.example/", "hxxps://gov.uz@evil.example/"],
    ["AC-060-6 port", "https://gov.uz:8443/", "hxxps://gov.uz:8443/"],
    ["AC-060-6 look-alike letters", "https://gоv.uz/", "hxxps://gоv.uz/"],
    ["AC-060-6 carried", "https://gov.uz/?to=https://evil.example", "hxxps://gov.uz/?to=hxxps://evil.example"],
    ["AC-060-6 not a URL", "https://", "hxxps://"],
    ["AC-060-6 in a sentence", `(${EVIL}), ${OFFICIAL}`, `(hxxps://evil.example/pay?x=1), hxxps://gov.uz/oz/migration/news`],
    ["AC-060-6 no address after it", "http: https:", "hxxp: hxxps:"],
    ["AC-060-6 other words", "http, httpd, HTTP 429", "http, httpd, HTTP 429"],
  ])("%s", (_name, text, expected) => {
    expect(defang(text)).toBe(expected);
  });

  // Where a browser goes with these is not where they seem to go. `host` proves it.
  it.each([
    ["AC-060-6 quote before @", "https://gov.uz'@evil.example/x", "evil.example"],
    ["AC-060-6 double quote before @", 'https://gov.uz"@evil.example/x', "evil.example"],
    ["AC-060-6 angle bracket before @", "https://gov.uz<@evil.example/x", "evil.example"],
    ["AC-060-6 closing bracket before @", "https://gov.uz>@evil.example/x", "evil.example"],
    ["AC-060-6 backtick before @", "https://gov.uz`@evil.example/x", "evil.example"],
    ["AC-060-6 space before @", "https://gov.uz @evil.example/x", "evil.example"],
    ["AC-060-6 tab in the host", "https://gov.uz\t.evil.example/x", "gov.uz.evil.example"],
    ["AC-060-6 line feed in the host", "https://gov.uz\n.evil.example/x", "gov.uz.evil.example"],
    ["AC-060-6 carriage return in the host", "https://gov.uz\r\n.evil.example/x", "gov.uz.evil.example"],
    ["AC-060-6 one slash", "https:/evil.example/x", "evil.example"],
    ["AC-060-6 no slash", "https:evil.example/x", "evil.example"],
    ["AC-060-6 backslashes", "https:\\\\evil.example/x", "evil.example"],
    ["AC-060-6 one backslash", "http:\\evil.example/x", "evil.example"],
    ["AC-060-6 many slashes", "https:////evil.example/x", "evil.example"],
    ["AC-060-6 tab in the scheme", "ht\ttps://evil.example/x", "evil.example"],
    ["AC-060-6 line feed before the colon", "https\n://evil.example/x", "evil.example"],
  ])("%s", (_name, text, host) => {
    expect(new URL(text).hostname).toBe(host);
    expect(isAllowedUrl(text)).toBe(false);
    for (const shown of [defang(text), defang(`a ${text} b`), traceText(text)]) {
      expect(shown).toMatch(/hx[\t\r\n]*xps?[\t\r\n]*:/);
      expect(shown.replace(/[\t\r\n]/g, "")).not.toMatch(/https?:/i);
    }
    // In JSON a tab is a backslash and a `t`, which no browser skips.
    expect(traceText({ [text]: [text] })).not.toMatch(/https?:/i);
    // What is left is no web address, wherever it is pasted.
    expect(new URL(defang(text)).protocol).toMatch(/^hxxps?:$/);
  });

  it.each([
    ["AC-060-6 link to an official page", OFFICIAL, true],
    ["AC-060-6 link to an official subdomain", "https://my.migration.uz/a", true],
    ["AC-060-6 no link: http", "http://gov.uz/", false],
    ["AC-060-6 no link: suffix", "https://gov.uz.evil.example/", false],
    ["AC-060-6 no link: prefix", "https://notgov.uz/", false],
    ["AC-060-6 no link: user part", "https://gov.uz@evil.example/", false],
    ["AC-060-6 no link: port", "https://gov.uz:8443/", false],
    ["AC-060-6 no link: look-alike letters", "https://gоv.uz/", false],
    ["AC-060-6 no link: not a URL", "https://", false],
  ])("%s", (_name, url, allowed) => {
    expect(isAllowedUrl(url)).toBe(allowed);
  });

  it("REQ-060-19 values of any type become defanged text", () => {
    expect(traceText({ a: [EVIL] })).toContain("hxxps://evil.example");
    expect([traceText(null), traceText(3), traceText(undefined)]).toEqual(["null", "3", "undefined"]);
    expect(isAllowedUrl("javascript:alert(1)//gov.uz")).toBe(false);
  });

  it("REQ-060-19 only an official source is a link", async () => {
    const cards = [card(), card({ source_url: EVIL }), card({ source_url: "javascript:alert(1)" })];
    const { root, ask } = await open(ok(answer({ cards })));
    await ask("질문");
    const links = Array.from(root.querySelectorAll("a"));
    expect(links.map((a) => a.getAttribute("href"))).toEqual([OFFICIAL]);
    expect(links[0]!.rel).toBe("noopener noreferrer");
  });
});

describe("REQ-060-15 conversation", () => {
  it("REQ-060-15 a sample question is sent as the chosen persona, without any identity", async () => {
    const { root, server, sent } = await open();
    await click(allByTestId(root, "sample")[0]!);
    const [body] = sent();
    expect(body).toEqual({ persona_id: "D", message: SAMPLES.ko[0], lang: "ko", session_id: body!.session_id });
    expect(body!.session_id).toMatch(/^[A-Za-z0-9_-]{8,64}$/);
    expect(Object.keys(server.calls[0]!.headers).sort()).toEqual(["Accept", "Content-Type"]);
    expect(byTestId(root, "agent-card")!.textContent).toContain("용접 공지");
  });

  it("REQ-060-15 another persona is another conversation", async () => {
    const { root, sent, ask } = await open();
    await ask("하나");
    await ask("둘");
    await changeValue(byTestId(root, "persona"), "unregistered");
    expect(allByTestId(root, "answer")).toHaveLength(0);
    expect(byTestId(root, "trace")).toBeNull();
    await ask("셋");
    const bodies = sent();
    expect(bodies.map((b) => b.persona_id)).toEqual(["D", "D", "unregistered"]);
    expect(bodies[0]!.session_id).toBe(bodies[1]!.session_id);
    expect(bodies[2]!.session_id).not.toBe(bodies[0]!.session_id);
  });

  it("REQ-060-15 an answer for the previous persona is dropped", async () => {
    let release: (value: PlaygroundChatResponse) => void = () => {};
    const api = { chat: () => new Promise<PlaygroundChatResponse>((resolve) => (release = resolve)) };
    mounted = await mount(<PlaygroundApp api={api} />);
    const root = mounted.container;
    await click(allByTestId(root, "sample")[0]!);
    expect(byTestId(root, "waiting")).not.toBeNull();
    expect((byTestId(root, "sample") as HTMLButtonElement).disabled).toBe(true);
    await changeValue(byTestId(root, "persona"), "E");
    release(answer());
    await settle();
    expect(byTestId(root, "answer")).toBeNull();
    expect(byTestId(root, "trace")).toBeNull();
  });

  it("REQ-060-15 language changes the texts, the samples and the request", async () => {
    const { root, sent } = await open();
    await changeValue(byTestId(root, "lang"), "uz");
    expect(byTestId(root, "send")!.textContent).toBe(STRINGS.uz.send);
    await click(allByTestId(root, "sample")[2]!);
    expect(sent()[0]).toMatchObject({ lang: "uz", message: SAMPLES.uz[2] });
  });

  it("AC-060-6 an answer without the LLM says so", async () => {
    const offline = answer({ status: "fallback_offline", cards: [card({ kind: "offline", source_label: "[OFFLINE]" })] }, STEPS, [
      "rate_limited",
    ]);
    const { root, ask } = await open(ok(offline), ok(answer({ status: "fallback_cached" })));
    await ask("하나");
    expect(byTestId(root, "fallback")!.textContent).toBe(STRINGS.ko.offline);
    expect(byTestId(root, "agent-card")!.textContent).toContain("[OFFLINE]");
    expect(byTestId(root, "trace-flags")!.textContent).toBe("rate_limited");
    await ask("둘");
    expect(allByTestId(root, "fallback")[1]!.textContent).toBe(STRINGS.ko.cached);
  });

  it("REQ-060-8 a calendar proposal is a preview and no button", async () => {
    const cards = [card({ calendar_proposal: { notice_id: "demo:welding-ship", callback_data: null } })];
    const { root, ask } = await open(ok(answer({ cards })));
    await ask("질문");
    const preview = byTestId(root, "calendar-preview")!;
    expect(preview.textContent).toContain(STRINGS.ko.calendarPreview);
    expect(preview.closest("button, a")).toBeNull();
  });

  it("REQ-060-15 a failed request can be tried again in the same conversation", async () => {
    const { root, sent, ask } = await open(err(500, "internal_error"), ok(answer()));
    await ask("질문");
    const alert = byTestId(root, "error")!;
    expect(alert.textContent).toContain(STRINGS.ko.error);
    await click(alert.querySelector("button"));
    expect(byTestId(root, "error")).toBeNull();
    expect(allByTestId(root, "answer")).toHaveLength(1);
    expect(sent()[1]).toEqual(sent()[0]);
  });

  it("REQ-060-15 an empty question is not sent", async () => {
    const { server, ask } = await open();
    await ask("   ");
    expect(server.calls).toHaveLength(0);
  });
});

describe("REQ-060-19 what the page must not do", () => {
  const sources = import.meta.glob<string>("./*.{ts,tsx}", { query: "?raw", import: "default", eager: true });

  it("REQ-060-19 no raw HTML, no web storage, no admin token, no browser clock", () => {
    const product = Object.entries(sources).filter(([path]) => !path.includes(".test."));
    expect(product.length).toBeGreaterThanOrEqual(5);
    const rawHtml = ["dangerously", "Set", "Inner", "HTML"].join("");
    const banned = [rawHtml, "innerHTML", "localStorage", "sessionStorage", "indexedDB", "document.cookie"];
    for (const [path, source] of product) {
      for (const word of [...banned, "X-Admin-Token", "initData", "new Date", "Date.now"]) {
        expect(source.includes(word), `${word} in ${path}`).toBe(false);
      }
    }
  });

  it("REQ-060-19 a conversation leaves nothing in web storage", async () => {
    const write = vi.spyOn(Storage.prototype, "setItem");
    const { ask } = await open();
    await ask("질문");
    expect(write).not.toHaveBeenCalled();
    expect(document.cookie).toBe("");
  });

  it("REQ-060-15 session ids are random", () => {
    const ids = new Set(Array.from({ length: 50 }, newSessionId));
    expect(ids.size).toBe(50);
    for (const id of ids) expect(id).toMatch(/^[0-9a-f]{32}$/);
  });
});

describe("Playground texts and route", () => {
  it("has every text in 4 languages, Uzbek in Latin letters", () => {
    const flat = (lang: (typeof LANGS)[number]) =>
      Object.values(STRINGS[lang]).flatMap((v: string | Record<string, string>) =>
        typeof v === "string" ? [v] : Object.values(v),
      );
    for (const lang of LANGS) {
      expect(flat(lang).every((v) => v.trim() !== "")).toBe(true);
      expect(SAMPLES[lang]).toHaveLength(SAMPLES.ko.length);
      expect(Object.keys(STRINGS[lang].personas).sort()).toEqual([...PERSONA_IDS].sort());
    }
    expect([...flat("uz"), ...SAMPLES.uz].join("")).not.toMatch(/[Ѐ-ӿ]/);
  });

  it("mounts at /playground, without Telegram", async () => {
    expect(isPlaygroundPath("/playground") && isPlaygroundPath("/playground/")).toBe(true);
    expect(isPlaygroundPath("/playgrounds")).toBe(false);
    expect(resolveRoute("/playground")?.id).toBe("playground");
    expect(resolveRoute("/")).toBeNull();
    mounted = await mount(<App pathname="/playground" />);
    await vi.waitFor(() => expect(byTestId(document.body, "playground")).not.toBeNull(), 10_000);
    await settle();
    expect(byTestId(mounted.container, "persona")).not.toBeNull();
  });
});
