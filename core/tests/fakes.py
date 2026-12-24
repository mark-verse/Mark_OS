"""Test doubles shared by the brain tests. Messages are plain dicts so tests can read them easily."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from jarvis.brain.types import ModelReply, ToolCall, ToolResultItem, Usage

DEFAULT_USAGE = Usage(100, 0, 10)


class FakeChatModel:
    """A ChatModel that returns (or raises) scripted replies in order and records every request."""

    def __init__(self, replies: list[ModelReply | Exception]) -> None:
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


def write_minimal_pdf(path: Path, pages: list[str]) -> None:
    """A small valid PDF with one line of Helvetica text per page (ASCII only), for tests."""
    count = len(pages)
    page_ids = [3 + 2 * i for i in range(count)]
    font_id = 3 + 2 * count
    bodies: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % i for i in page_ids)
           + b"] /Count %d >>" % count,
        font_id: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for page_id, text in zip(page_ids, pages, strict=True):
        stream = b"BT /F1 18 Tf 72 720 Td (" + text.encode("ascii") + b") Tj ET"
        bodies[page_id] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                           b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (page_id + 1, font_id))
        bodies[page_id + 1] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj_id in range(1, font_id + 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % obj_id + bodies[obj_id] + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (font_id + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (font_id + 1, xref_at)
    path.write_bytes(bytes(out))
