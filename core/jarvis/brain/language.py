"""Tell English, Tamil (Tamil script) and Tanglish (Tamil written in Latin letters) apart."""

from __future__ import annotations

import re
from typing import Literal

Lang = Literal["en", "ta", "tanglish"]

_TAMIL_SCRIPT = re.compile("[\u0b80-\u0bff]")
_WORD = re.compile(r"[a-z]+")
# Common Tamil words and particles as people type them in Latin letters. Names such as "amma" are left
# out on purpose: English sentences use them too.
_TANGLISH_WORDS = frozenset({
    "enna", "yenna", "sollu", "sollunga", "pannu", "pannunga", "pannanum", "pannalama", "irukku",
    "irukka", "inniki", "innikku", "ippo", "ippa", "nimisham", "nimishathula", "nimishattula", "evlo",
    "evvalavu", "eppadi", "epdi", "seri", "illa", "illai", "venum", "venam", "vendam", "mudiyum",
    "mudiyuma", "theriyum", "theriyuma", "romba", "konjam", "paaru", "podu", "kaattu", "aachu",
    "nu", "ku", "la", "da", "adha", "idha", "adhai", "athai", "thirumba", "maathu", "maathunga", "maathidu",
    "pannidu", "vechidu", "pazhaya", "munnadi",
    "niruthu", "nirutthu", "niruttu", "niruthunga", "nirutthunga", "niruthidu", "nirutthidu",
})


def detect_language(text: str) -> Lang:
    if _TAMIL_SCRIPT.search(text):
        return "ta"
    if any(word in _TANGLISH_WORDS for word in _WORD.findall(text.lower())):
        return "tanglish"
    return "en"
