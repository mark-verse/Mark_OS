"""Risk tiers and gate decisions (spec section 6.6)."""

from __future__ import annotations

from enum import IntEnum, StrEnum


class RiskTier(IntEnum):
    READ_ONLY = 0  # runs automatically, logged
    REVERSIBLE = 1  # runs automatically, logged, added to the undo journal
    CONSEQUENTIAL = 2  # always needs explicit approval
    FORBIDDEN = 3  # always blocked, logged, explained


class Decision(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    BLOCK = "block"


def decision_for_tier(tier: RiskTier) -> Decision:
    if tier is RiskTier.FORBIDDEN:
        return Decision.BLOCK
    if tier is RiskTier.CONSEQUENTIAL:
        return Decision.ASK
    return Decision.ALLOW
