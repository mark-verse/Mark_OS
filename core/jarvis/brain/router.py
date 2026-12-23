"""Model router: picks the model for a whole turn (Gemini validates thought signatures within a turn)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from jarvis.brain.language import Lang
from jarvis.brain.replies import reply
from jarvis.brain.usage import UsageMeter
from jarvis.config import ModelsConfig
from jarvis.storage.settings import KeyType

Tier = Literal["fast", "default", "deep"]
DEEP_MIN_REMAINING = 3  # a typical tool-using turn needs about three requests

_DEEP_PHRASES = (
    "think carefully", "think hard", "think deeply", "step by step", "in detail", "deep think",
    "nalla yosi", "yosichu", "detail ah", "vilakkama",
    "நன்றாக யோசி", "யோசித்து", "விரிவாக", "படிப்படியாக",
)


@dataclass(frozen=True)
class Route:
    model: str
    tier: Tier
    thinking: str
    notice: str | None = None  # shown to the owner when the router had to pick another model


def wants_deep(text: str) -> bool:
    lowered = text.lower()
    return any(phrase in lowered for phrase in _DEEP_PHRASES)


def display_name(model_id: str) -> str:
    """"gemini-3.5-flash-lite" -> "Gemini 3.5 Flash Lite"."""
    return " ".join(part.capitalize() for part in model_id.split("-"))


def choose_route(text: str, models: ModelsConfig, meter: UsageMeter, key_type: KeyType,
                 lang: Lang = "en") -> Route | None:
    """The model, tier and thinking level for this turn, or None when no model has free requests left."""
    deep_asked = wants_deep(text)
    if key_type == "paid":  # paid quotas are far higher; Google's own 429 is the signal there
        if deep_asked:
            return Route(models.deep, "deep", models.deep_thinking)
        return Route(models.default, "default", models.default_thinking)

    if deep_asked:
        left = meter.remaining_today(models.deep)
        if left is None or left >= DEEP_MIN_REMAINING:
            return Route(models.deep, "deep", models.deep_thinking)

    for index, model in enumerate([models.default, *models.fallbacks]):
        if meter.is_exhausted(model):
            continue
        notice = None
        if deep_asked:
            notice = reply("deep_unavailable", lang, deep=display_name(models.deep),
                           model=display_name(model))
        elif index > 0:
            notice = reply("using_fallback", lang, model=display_name(model))
        return Route(model, "default", models.default_thinking, notice)
    return None
