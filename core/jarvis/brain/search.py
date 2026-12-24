"""Web search through Gemini's Google Search grounding: paid keys only, inside the owner's budget.

Free keys can't use Search grounding on the default model, so the tool explains that and offers a
Google search in the browser instead. Every search is recorded in the usage meter (tokens and queries).
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import quote_plus

from jarvis import secrets
from jarvis.brain.types import SearchAnswer, Searcher
from jarvis.brain.usage import UsageMeter
from jarvis.config import JarvisConfig
from jarvis.storage.settings import AppSettings

SearcherFactory = Callable[[str], Searcher]  # API key -> a ready searcher (closed after each search)


class SearchUnavailable(Exception):
    """Web search can't run now; the message says why and what the owner can do instead."""


def browser_search_url(query: str) -> str:
    return f"https://www.google.com/search?q={quote_plus(query)}"


class WebSearch:
    def __init__(self, config: JarvisConfig, settings: AppSettings, meter: UsageMeter,
                 searcher_factory: SearcherFactory,
                 get_key: Callable[[str], str | None] = secrets.get_secret) -> None:
        self._config = config
        self._settings = settings
        self._meter = meter
        self._factory = searcher_factory
        self._get_key = get_key

    async def search(self, query: str) -> SearchAnswer:
        key = self._get_key(secrets.GEMINI_API_KEY)
        if not key:
            raise SearchUnavailable("Web search needs a Gemini API key. The owner can add one in Settings.")
        if self._settings.key_type() != "paid":
            raise SearchUnavailable(
                "Web search needs a paid Gemini key; Google doesn't include Search on free keys for this "
                "model. Tell the user, and offer to open this Google search in their browser instead: "
                f"{browser_search_url(query)}")
        over = self._meter.periods_over()
        if over:
            when = "today" if over[0] == "day" else "this month"
            raise SearchUnavailable(f"The Gemini budget for {when} is reached, so I didn't search. The owner "
                                    "can raise the budget in Settings or approve going past it.")
        model = self._config.models.default
        searcher = self._factory(key)
        try:
            answer = await searcher.search(model=model, query=query)
        finally:
            await searcher.aclose()
        self._meter.record(model, "paid", answer.usage, searches=answer.queries)
        return answer
