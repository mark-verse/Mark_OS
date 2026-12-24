"""Provider-neutral brain types: what the agent loop needs from any chat model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

LOCAL_ID_PREFIX = "local-"  # tool-call ids we make up when the provider sends none


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0  # all prompt tokens, cached ones included
    cached_tokens: int = 0
    output_tokens: int = 0  # reply plus thinking tokens (both are billed as output)

    def __add__(self, other: Usage) -> Usage:
        return Usage(self.input_tokens + other.input_tokens, self.cached_tokens + other.cached_tokens,
                     self.output_tokens + other.output_tokens)


@dataclass(frozen=True)
class ModelReply:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    message: Any  # the provider's own assistant message, appended to history unchanged
    finish_reason: str  # stop | tool_calls | max_tokens | malformed_function_call


@dataclass(frozen=True)
class SearchAnswer:
    """A web search answer from the provider's own search grounding."""

    text: str
    sources: list[tuple[str, str]]  # (title, url), in the order the provider listed them, no repeats
    queries: int  # estimated billable searches (the provider can bill more than it lists)
    usage: Usage


@dataclass(frozen=True)
class ToolResultItem:
    call: ToolCall
    output: str
    is_error: bool = False


class BrainError(Exception):
    """Base class for errors the agent loop knows how to explain."""


class AuthError(BrainError):
    """The provider rejected the API key."""


class TransientError(BrainError):
    """Network trouble or a provider-side 5xx; worth one retry."""


class BlockedError(BrainError):
    """The provider's safety filter blocked the request or the reply."""


class ModelError(BrainError):
    """Anything else the provider returned that we cannot use."""


class RateLimitedError(BrainError):
    def __init__(self, message: str, retry_after_s: float | None = None, daily: bool = False) -> None:
        super().__init__(message)
        self.retry_after_s = retry_after_s
        self.daily = daily  # True when the per-day quota is used up (no point retrying today)


class ChatModel(Protocol):
    async def complete(self, *, model: str, system: str, history: list[Any], tools: list[dict[str, Any]],
                       thinking: str | None, max_output_tokens: int) -> ModelReply: ...

    def user_message(self, text: str) -> Any: ...

    def assistant_message(self, text: str) -> Any: ...

    def tool_results_message(self, results: list[ToolResultItem]) -> Any: ...

    async def aclose(self) -> None: ...


class Searcher(Protocol):
    async def search(self, *, model: str, query: str) -> SearchAnswer: ...

    async def aclose(self) -> None: ...
