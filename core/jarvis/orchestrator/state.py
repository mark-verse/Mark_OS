"""Assistant state machine (spec section 5.2)."""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum


class AssistantState(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    THINKING = "thinking"
    ACTING = "acting"
    AWAITING_APPROVAL = "awaiting_approval"
    SPEAKING = "speaking"
    CANCELLED = "cancelled"
    ERROR = "error"


S = AssistantState
_TRANSITIONS: dict[AssistantState, set[AssistantState]] = {
    S.IDLE: {S.LISTENING, S.THINKING},
    S.LISTENING: {S.TRANSCRIBING, S.IDLE},
    S.TRANSCRIBING: {S.THINKING, S.IDLE},
    S.THINKING: {S.ACTING, S.SPEAKING, S.IDLE, S.AWAITING_APPROVAL},
    S.ACTING: {S.THINKING, S.AWAITING_APPROVAL, S.SPEAKING, S.IDLE},
    S.AWAITING_APPROVAL: {S.ACTING, S.THINKING, S.IDLE},
    S.SPEAKING: {S.IDLE, S.LISTENING},
    S.CANCELLED: {S.IDLE},
    S.ERROR: {S.IDLE},
}


class InvalidTransition(Exception):
    pass


class StateMachine:
    def __init__(self, on_change: Callable[[AssistantState, AssistantState], None] | None = None):
        self.state = S.IDLE
        self._on_change = on_change

    def can(self, target: AssistantState) -> bool:
        return target in (S.CANCELLED, S.ERROR) or target in _TRANSITIONS[self.state]

    def transition(self, target: AssistantState) -> None:
        if target == self.state:
            return
        if not self.can(target):
            raise InvalidTransition(f"{self.state} -> {target}")
        previous, self.state = self.state, target
        if self._on_change:
            self._on_change(previous, target)
