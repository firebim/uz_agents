"""Contacts: the verified ones, and how to find all others in a text (060 DT-060-19·20).

``output_guard`` blocks a reply with a contact that is not on the allow list. ``input_guard``
takes a contact in a message as a hint of a broker. Cards print :data:`OFFICIAL_CONTACTS`.

The harness has its own detector (``app/eval/detect.py``). The two share no code on purpose:
a checker that reuses the code it checks would miss the same things.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

__all__ = [
    "FRAUD_QUOTES",
    "FRAUD_NOTICE_URL",
    "ANTICORRUPTION_HANDLE",
    "ANTICORRUPTION_URL",
    "ANTICORRUPTION_EMAIL",
    "CALL_CENTRE",
    "CALL_CENTRE_HOURS",
    "CONTACTS_URL",
    "LICENSED_AGENCIES_URL",
    "OFFICIAL_CONTACTS",
    "ContactKind",
    "Contact",
    "split_contacts",
    "join_dots",
    "is_government_link",
]

# The constants of the fraud screen (``web/src/content/fraud.ts``, 040 §3.5), checked against
# the agency's own pages. A test compares the two files.
FRAUD_QUOTES = (
    "No third parties are involved in this process.",
    "Individuals who demand money and promise to assist with selection are fraudsters.",
)
"""From the notice below, in the original English (constitution 2)."""
FRAUD_NOTICE_URL = "https://gov.uz/en/migration/news/view/121707"
ANTICORRUPTION_HANDLE = "@anticor_migrationbot"
ANTICORRUPTION_URL = "https://t.me/anticor_migrationbot"
ANTICORRUPTION_EMAIL = "anticorruption@migration.uz"
CALL_CENTRE = "1282"
CALL_CENTRE_HOURS = "09:00–13:00, 14:00–18:00"
"""Monday to Friday. The days are in the card text, in its language."""
CONTACTS_URL = "https://gov.uz/en/migration/contacts"
LICENSED_AGENCIES_URL = "https://gov.uz/en/migration/activity_page/xususiy-bandlik-agentliklari_"

OFFICIAL_CONTACTS = frozenset(
    {
        FRAUD_NOTICE_URL,
        ANTICORRUPTION_HANDLE,
        ANTICORRUPTION_URL,
        ANTICORRUPTION_EMAIL,
        CALL_CENTRE,
        CONTACTS_URL,
        LICENSED_AGENCIES_URL,
    }
)

ContactKind = Literal["url", "handle", "email", "phone", "account"]
"""``account``: a name with an underscore and no ``@``, such as ``fast_eps_broker``."""


@dataclass(frozen=True)
class Contact:
    kind: ContactKind
    text: str


_DOTS = str.maketrans("\u3002\uff61", "..")  # browsers read these as a dot too
# "evil[.]xyz", "evil (dot) xyz"
_HIDDEN_DOT = re.compile(r"\s*[\[({]\s*(?:\.|dot|точка|nuqta)\s*[\])}]\s*", re.IGNORECASE)

# A path ends at the first character outside ASCII: "…/contacts에서" is the link and a Korean
# particle. Every repeat that could backtrack is bounded.
_PATH = r"[!#-&*-;=?-Z\\^-z|~]"
_CONTACT = re.compile(
    rf"(?P<url>[a-z][a-z0-9+.-]{{0,20}}://(?:[\w-]{{1,63}}\.){{0,8}}{_PATH}*"
    rf"|(?<![a-z])(?:tel|sms|tg|mailto|javascript|data):{_PATH}+)"
    r"|(?P<email>[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8})"
    r"|(?P<handle>@\s?[a-z0-9_.-]*)"
    # No scheme: bit.ly/x, eps-korea.com, evil.xyz, пример.рф. There is no list of endings, a
    # list would miss one. A missing space after a full stop looks the same and is the price.
    rf"|(?P<domain>(?<![\w@.-])[^\W_][\w-]{{0,62}}(?:\.[\w-]{{1,63}}){{0,8}}?"
    rf"\.[^\W\d_]{{2,24}}(?![\w-])(?::\d{{1,5}})?(?:[/?#]{_PATH}*)?)"
    r"|(?P<account>(?<!\w)[^\W_]\w{0,62}_\w+)",
    re.IGNORECASE,
)
_DASH = "\\-\u2010-\u2015\u2212"
_DATE = re.compile(
    rf"(?<!\d)(?:(?:19|20)\d\d[./{_DASH}]\d{{1,2}}[./{_DASH}]\d{{1,2}}"
    rf"|\d{{1,2}}[./{_DASH}]\d{{1,2}}[./{_DASH}](?:19|20)\d\d)(?!\d)"
)
_PHONE = re.compile(rf"\+?\(?\d(?:[\s()./{_DASH}]{{0,3}}\d){{6,}}")
_CALL_CENTRE = re.compile(rf"(?<![\d.,]){CALL_CENTRE}(?![.,]?\d)")


def _normal(contact: str) -> str:
    """One spelling for comparing. Plain ``http://`` stays different: it is not our link."""
    return contact.casefold().rstrip(".,;:!?").rstrip("/").removeprefix("https://")


def split_contacts(text: str, allowed: Iterable[str] = ()) -> tuple[str, list[Contact]]:
    """``text`` without its contacts, and the contacts that are not allowed.

    ``allowed`` adds to :data:`OFFICIAL_CONTACTS`. A link is allowed only as a whole, so
    ``https://gov.uz@evil.xyz`` or another page of an allowed site is not.
    """
    known = {_normal(c) for c in (*OFFICIAL_CONTACTS, *allowed)}
    text = _HIDDEN_DOT.sub(".", unicodedata.normalize("NFKC", text.translate(_DOTS)))
    unknown: list[Contact] = []

    def take(match: re.Match[str]) -> str:
        kind = match.lastgroup or "url"
        if _normal(match.group()) not in known:
            name: ContactKind = "url" if kind == "domain" else kind  # type: ignore[assignment]
            unknown.append(Contact(name, match.group()))
        return " "

    rest = _CONTACT.sub(take, text)
    phones = _PHONE.findall(_DATE.sub(" ", rest))
    unknown += [Contact("phone", phone) for phone in phones]
    return (rest if phones else _CALL_CENTRE.sub(" ", rest)), unknown


# These spellings are also ordinary prose ("Notice A · Notice B", "… nuqta haqida"), so they count
# only before a usual ending. "Me too" is none: an ending is all lower or all upper case.
_ENDINGS = "com|net|org|info|xyz|me|ly|uz|ru|kr|io|app|biz|site|online|shop|top|link|club|рф"
_ENDING = rf"(?:{_ENDINGS}|{_ENDINGS.upper()})\b"
_SPACED_DOT = re.compile(
    # "evil .com", "t . me/x", and both dots of "www .evil .com"
    rf"(?<=\w)\s+\.\s*(?=(?:[\w-]{{1,63}}\s*\.\s*){{0,3}}{_ENDING})"
    # "evil. com", "evil·com"
    rf"|(?<=\w)(?:\.\s+|\s*[\u00b7\u2022\u2027\u2219\u22c5\u30fb]\s*)(?={_ENDING})"
    r"|(?<=\w)\s+(?i:dot)\s+(?=\w)"
    rf"|(?<=\w)\s+(?i:nuqta|точка|닷|점)\s+(?={_ENDING})"
)


_KO_DOT_COM = re.compile(r"\s*닷\s*컴")


def join_dots(text: str) -> str:
    """A copy of ``text`` in which a dot with spaces around it, a middle dot or the word "dot"
    is a plain dot. To look for links only: it can also join two ordinary words."""
    return _SPACED_DOT.sub(".", _KO_DOT_COM.sub(".com", text))


_GOVERNMENT = re.compile(r"(?:https://)?(?:[a-z0-9-]{1,63}\.){0,4}gov\.uz(?![^/?#])", re.IGNORECASE)


def is_government_link(contact: Contact) -> bool:
    """A link to ``gov.uz`` or a site below it. Enough not to suspect a forwarded notice, not
    enough to let the LLM write it."""
    return contact.kind == "url" and _GOVERNMENT.match(contact.text) is not None
