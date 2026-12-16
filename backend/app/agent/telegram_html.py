"""An agent answer as Telegram messages (060 REQ-060-8·12, constitution 4·5).

Titles, quotes and document names come from a web page and the commentary from an LLM, so every
line is escaped here, whatever it is (``parse_mode=HTML``). The only markup is our own ``<b>``
around a card's first line.

An answer longer than one message (4096) is split between cards, then between lines, then
between words. Text is cut before it is escaped, so no cut can fall inside ``&amp;`` or a tag.
Each message ends with the no-brokerage line and the demo date: users forward single messages.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.agent.card_text import text
from app.agent.chat import TurnResult
from app.core.clock import BusinessDate
from app.notify.render import (
    MAX_MESSAGE_LENGTH,
    CallbackButton,
    OutgoingMessage,
    escape,
    telegram_length,
)
from app.schemas.agent import AgentCard
from app.schemas.common import Lang

__all__ = ["render_answer", "render_note"]

_GAP = "\n\n"
_BUTTON_ID_MAX_CHARS = 40


@dataclass(frozen=True)
class _Line:
    text: str
    bold: bool = False

    def html(self) -> str:
        return f"<b>{escape(self.text)}</b>" if self.bold else escape(self.text)


@dataclass(frozen=True)
class _Block:
    """Lines that belong together, and the button under them."""

    lines: tuple[_Line, ...]
    button: CallbackButton | None = None


def _card_block(card: AgentCard) -> _Block:
    lines = [_Line(card.source_label)] if card.source_label else []
    lines += [_Line(line, bold=i == 0) for i, line in enumerate(card.lines)]
    if card.source_url and not any(card.source_url in line for line in card.lines):
        lines.append(_Line(card.source_url))  # constitution 4: always the original
    button = None
    proposal = card.calendar_proposal
    if proposal is not None and proposal.callback_data is not None:
        label = proposal.notice_id[:_BUTTON_ID_MAX_CHARS]
        button = CallbackButton(text("calendar_button", card.lang, v=label), proposal.callback_data)
    return _Block(tuple(lines), button)


def _cut(line: _Line, room: int) -> Iterator[_Line]:
    """``line`` in parts that each fit ``room`` when escaped, cut at a space if there is one."""
    room -= len("<b></b>") if line.bold else 0
    rest = line.text
    while True:
        size = end = 0
        for char in rest:
            size += telegram_length(escape(char))
            if size > room:
                break
            end += 1
        if end == len(rest):
            yield _Line(rest, line.bold)
            return
        space = rest.rfind(" ", 1, end + 1)
        cut = space if space > end // 2 else end
        yield _Line(rest[:cut], line.bold)
        rest = rest[cut:].lstrip()


def _parts(block: _Block, room: int) -> list[str]:
    """The block as HTML, in as few parts of at most ``room`` as its lines allow."""
    parts: list[str] = []
    for line in block.lines:
        for piece in _cut(line, room):
            html = piece.html()
            if parts and telegram_length(parts[-1]) + 1 + telegram_length(html) <= room:
                parts[-1] += f"\n{html}"
            else:
                parts.append(html)
    return parts


def _messages(blocks: Sequence[_Block], footer: str) -> list[OutgoingMessage]:
    room = MAX_MESSAGE_LENGTH - telegram_length(_GAP + footer)
    made: list[tuple[str, list[CallbackButton]]] = []
    for block in blocks:
        for part in _parts(block, room):
            together = made[-1][0] + _GAP + part if made else part
            if made and telegram_length(together) <= room:
                made[-1] = (together, made[-1][1])
            else:
                made.append((part, []))
        if block.button is not None:  # under the end of its card
            made[-1][1].append(block.button)
    return [
        OutgoingMessage(body + (_GAP + footer if footer else ""), callbacks=tuple(buttons))
        for body, buttons in made
    ]


def _demo_line(lang: Lang, business: BusinessDate) -> list[str]:
    return [text("demo_clock", lang, date=business.today)] if business.demo_mode else []


def render_answer(result: TurnResult, lang: Lang, business: BusinessDate) -> list[OutgoingMessage]:
    """The whole answer in order: ``[OFFLINE]`` first if there is one, then the commentary, then
    the cards. ``business`` dates an answer that has no card to say it (REQ-030-16)."""
    offline = [c for c in result.cards if c.kind == "offline"]
    cards = [c for c in result.cards if c.kind != "offline"]
    blocks = [_card_block(card) for card in offline]
    if result.commentary:
        blocks.append(_Block((_Line(result.commentary),)))
    blocks += [_card_block(card) for card in cards]
    footers = [text("no_brokerage", lang)]
    footers += [c.demo_clock for c in result.cards if c.demo_clock] or _demo_line(lang, business)
    return _messages(blocks, escape("\n".join(dict.fromkeys(footers))))


def render_note(key: str, lang: Lang, business: BusinessDate) -> OutgoingMessage:
    """One fixed sentence of ``card_text``."""
    return OutgoingMessage(escape("\n".join([text(key, lang), *_demo_line(lang, business)])))
