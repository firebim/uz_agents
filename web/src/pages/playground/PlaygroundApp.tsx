/**
 * Public Web Agent Playground at `/playground` (060 REQ-060-15·19, AC-060-6): a conversation
 * with the agent as a synthetic persona, and next to it the trace of each answer.
 *
 * It is a page for a browser, not a mini app: no Telegram, no sign-in, no admin rights. The
 * trace comes with the answer, so a visitor sees their own turns and nobody else's. Nothing is
 * kept in the browser, and no date is read from its clock.
 */
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { API_BASE_URL } from "../../api/client";
import {
  AGENT_MESSAGE_MAX_CHARS,
  type AgentCard,
  type Lang,
  type PersonaId,
  type PlaygroundChatResponse,
} from "../../types/contracts";
import { defang, isAllowedUrl } from "./defang";
import { createPlaygroundApi, newSessionId, type PlaygroundApi } from "./playgroundApi";
import { LANG_NAMES, LANGS, PERSONA_IDS, SAMPLES, STRINGS, type PlaygroundStrings } from "./strings";
import { TraceViewer } from "./TraceViewer";

interface Turn {
  id: number;
  question: string;
  /** `null` while waiting, `"error"` if no answer arrived. */
  answer: PlaygroundChatResponse | "error" | null;
}

export function PlaygroundApp({ api }: { api: PlaygroundApi }) {
  const [lang, setLang] = useState<Lang>("ko");
  const [persona, setPersona] = useState<PersonaId>("D");
  const [session, setSession] = useState(newSessionId);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [shown, setShown] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const nextId = useRef(0);
  const current = useRef(session);
  const end = useRef<HTMLDivElement>(null);
  const s = STRINGS[lang];
  const waiting = turns.some((turn) => turn.answer === null);

  /** Another person, another conversation. An answer still on its way belongs to the old one. */
  const restart = useCallback((as: PersonaId) => {
    const fresh = newSessionId();
    current.current = fresh;
    setSession(fresh);
    setPersona(as);
    setTurns([]);
    setShown(null);
  }, []);

  const ask = async (question: string, retryOf?: number) => {
    const message = question.trim();
    if (!message || waiting) return;
    const id = nextId.current++;
    setTurns((old) => [...old.filter((turn) => turn.id !== retryOf), { id, question: message, answer: null }]);
    let answer: Turn["answer"];
    try {
      answer = await api.chat({ persona_id: persona, message, lang, session_id: session });
    } catch {
      answer = "error";
    }
    if (current.current !== session) return;
    setTurns((old) => old.map((turn) => (turn.id === id ? { ...turn, answer } : turn)));
    if (answer !== "error") setShown(id);
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (waiting) return;
    void ask(draft);
    setDraft("");
  };

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "nearest" });
  }, [turns]);

  const selected = turns.find((turn) => turn.id === shown)?.answer;
  const trace = selected && selected !== "error" ? selected.trace : null;

  return (
    <div lang={lang} data-testid="playground" className="mx-auto flex max-w-6xl flex-col gap-4 p-4">
      <header className="flex flex-col gap-2">
        <h1 className="text-xl font-semibold">{s.title}</h1>
        <p className="text-sm text-tg-hint">{s.intro}</p>
        <div className="flex flex-wrap items-end gap-3 text-sm">
          <label className="flex flex-col gap-1">
            {s.language}
            <select
              data-testid="lang"
              value={lang}
              onChange={(e) => setLang(e.target.value as Lang)}
              className="rounded border border-tg-hint bg-tg-bg p-2"
            >
              {LANGS.map((code) => (
                <option key={code} value={code}>
                  {LANG_NAMES[code]}
                </option>
              ))}
            </select>
          </label>
          <label className="flex min-w-0 flex-col gap-1">
            {s.persona}
            <select
              data-testid="persona"
              value={persona}
              onChange={(e) => restart(e.target.value as PersonaId)}
              className="max-w-full rounded border border-tg-hint bg-tg-bg p-2"
            >
              {PERSONA_IDS.map((id) => (
                <option key={id} value={id}>
                  {s.personas[id]}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            data-testid="reset"
            onClick={() => restart(persona)}
            className="rounded border border-tg-hint px-3 py-2"
          >
            {s.reset}
          </button>
        </div>
      </header>

      <div className="grid gap-4 lg:grid-cols-2">
        <main className="flex min-w-0 flex-col gap-3">
          <div data-testid="samples" aria-label={s.samples} role="group" className="flex flex-wrap gap-2">
            {SAMPLES[lang].map((question) => (
              <button
                key={question}
                type="button"
                data-testid="sample"
                disabled={waiting}
                onClick={() => void ask(question)}
                className="rounded-full bg-tg-secondary-bg px-3 py-1 text-left text-sm disabled:opacity-50"
              >
                {question}
              </button>
            ))}
          </div>

          <div data-testid="conversation" aria-live="polite" className="flex flex-col gap-3">
            {turns.length === 0 && <p className="text-sm text-tg-hint">{s.empty}</p>}
            {turns.map((turn) => (
              <div key={turn.id} className="flex flex-col gap-2">
                <div className="max-w-[85%] self-end rounded-lg bg-tg-button p-3 text-tg-button-text">
                  <span className="sr-only">{s.you}: </span>
                  <span className="whitespace-pre-wrap break-words">{defang(turn.question)}</span>
                </div>
                {turn.answer === null && (
                  <p data-testid="waiting" className="text-sm text-tg-hint">
                    {s.waiting}
                  </p>
                )}
                {turn.answer === "error" && (
                  <p role="alert" data-testid="error" className="text-sm text-tg-destructive">
                    {s.error}{" "}
                    <button type="button" className="underline" onClick={() => void ask(turn.question, turn.id)}>
                      {s.retry}
                    </button>
                  </p>
                )}
                {turn.answer !== null && turn.answer !== "error" && (
                  <Answer
                    answer={turn.answer}
                    s={s}
                    active={turn.id === shown}
                    onShowTrace={() => setShown(turn.id)}
                  />
                )}
              </div>
            ))}
            <div ref={end} />
          </div>

          <form onSubmit={submit} data-testid="composer" className="flex gap-2">
            <input
              data-testid="message"
              aria-label={s.placeholder}
              placeholder={s.placeholder}
              value={draft}
              maxLength={AGENT_MESSAGE_MAX_CHARS}
              autoComplete="off"
              onChange={(e) => setDraft(e.target.value)}
              className="min-w-0 flex-1 rounded border border-tg-hint bg-tg-bg p-2"
            />
            <button
              type="submit"
              data-testid="send"
              disabled={waiting || !draft.trim()}
              className="rounded bg-tg-button px-4 py-2 text-tg-button-text disabled:opacity-50"
            >
              {s.send}
            </button>
          </form>
        </main>

        <aside className="flex min-w-0 flex-col gap-3 self-start rounded-lg bg-tg-secondary-bg p-3">
          <h2 className="font-semibold">{s.trace}</h2>
          <p className="text-xs text-tg-hint">{s.traceNote}</p>
          <TraceViewer trace={trace} s={s} />
        </aside>
      </div>
    </div>
  );
}

interface AnswerProps {
  answer: PlaygroundChatResponse;
  s: PlaygroundStrings;
  active: boolean;
  onShowTrace: () => void;
}

function Answer({ answer: { reply }, s, active, onShowTrace }: AnswerProps) {
  const note =
    reply.status === "fallback_offline" ? s.offline : reply.status === "fallback_cached" ? s.cached : null;
  return (
    <article data-testid="answer" lang={reply.lang} className="flex flex-col gap-2">
      <span className="sr-only">{s.agent}: </span>
      {note !== null && (
        <p data-testid="fallback" className="text-xs text-tg-hint">
          {note}
        </p>
      )}
      {reply.commentary !== "" && (
        <p className="whitespace-pre-wrap break-words rounded-lg bg-tg-secondary-bg p-3">{defang(reply.commentary)}</p>
      )}
      {reply.cards.map((card, index) => (
        <Card key={index} card={card} s={s} />
      ))}
      <button
        type="button"
        data-testid="show-trace"
        aria-pressed={active}
        onClick={onShowTrace}
        className={`self-start text-sm underline ${active ? "font-semibold" : "text-tg-hint"}`}
      >
        {s.showTrace}
      </button>
    </article>
  );
}

/** A card as the server wrote it. Only a link to an official site can be opened. */
function Card({ card, s }: { card: AgentCard; s: PlaygroundStrings }) {
  const [title, ...lines] = card.lines;
  return (
    <section data-testid="agent-card" className="flex flex-col gap-1 rounded-lg border border-tg-hint p-3 text-sm">
      {title !== undefined && <h3 className="break-words font-semibold">{defang(title)}</h3>}
      {lines.map((line, index) => (
        <p key={index} className="whitespace-pre-wrap break-words">
          {defang(line)}
        </p>
      ))}
      {card.calendar_proposal && (
        <p
          data-testid="calendar-preview"
          className="self-start rounded border border-dashed border-tg-link px-2 py-1 text-tg-link"
        >
          📅 {s.calendarPreview}
        </p>
      )}
      {(card.source_label !== null || card.source_url !== null) && (
        <p className="break-all text-xs text-tg-hint">
          {card.source_label !== null && <span>{defang(card.source_label)} </span>}
          {card.source_url !== null &&
            (isAllowedUrl(card.source_url) ? (
              <a
                data-testid="source-link"
                href={card.source_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-tg-link underline"
              >
                {s.source}
              </a>
            ) : (
              <span>{defang(card.source_url)}</span>
            ))}
        </p>
      )}
      <p className="text-xs text-tg-hint">{defang(card.no_brokerage)}</p>
      {card.demo_clock !== null && <p className="text-xs text-tg-hint">{defang(card.demo_clock)}</p>}
    </section>
  );
}

const api = createPlaygroundApi({ baseUrl: API_BASE_URL });

/** Entry of the lazy chunk (`App.tsx`). */
export default function PlaygroundEntry() {
  return <PlaygroundApp api={api} />;
}
