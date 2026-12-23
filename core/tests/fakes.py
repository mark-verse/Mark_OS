"""Test doubles shared by the brain tests. Messages are plain dicts so tests can read them easily."""

from __future__ import annotations

import asyncio
from typing import Any

from jarvis.brain.types import BrainError, ModelReply, ToolCall, ToolResultItem, Usage

DEFAULT_USAGE = Usage(100, 0, 10)


class FakeChatModel:
    """A ChatModel that returns (or raises) scripted replies in order and records every request."""

    def __init__(self, replies: list[ModelReply | BrainError]) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []
        self.block: asyncio.Event | None = None  # when set, complete() waits on it before answering
        self.closed = False

    async def complete(self, *, model: str, system: str, history: list[Any], tools: list[dict[str, Any]],
                       thinking: str | None, max_output_tokens: int) -> ModelReply:
        self.calls.append({"model": model, "system": system, "history": list(history), "tools": tools,
                           "thinking": thinking, "max_output_tokens": max_output_tokens})
        if self.block is not None:
            await self.block.wait()
        item = self.replies.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def user_message(self, text: str) -> dict[str, Any]:
        return {"role": "user", "text": text}

    def assistant_message(self, text: str) -> dict[str, Any]:
        return {"role": "model", "text": text}

    def tool_results_message(self, results: list[ToolResultItem]) -> dict[str, Any]:
        return {"role": "tool", "results": [(r.call.id, r.output, r.is_error) for r in results]}

    async def aclose(self) -> None:
        self.closed = True


def text_reply(text: str, usage: Usage = DEFAULT_USAGE, finish_reason: str = "stop") -> ModelReply:
    return ModelReply(text=text, tool_calls=[], usage=usage, message={"role": "model", "text": text},
                      finish_reason=finish_reason)


def tool_reply(*calls: ToolCall, usage: Usage = DEFAULT_USAGE) -> ModelReply:
    return ModelReply(text="", tool_calls=list(calls), usage=usage,
                      message={"role": "model", "calls": [(c.id, c.name) for c in calls]},
                      finish_reason="tool_calls")
