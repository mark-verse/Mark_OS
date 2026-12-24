"""Tool registry: each tool is a function with a Pydantic input model plus safety metadata."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from jarvis.safety.policy import PRIVATE_DATA_KINDS, ToolMeta
from jarvis.safety.tiers import RiskTier


@dataclass(frozen=True)
class ToolResult:
    summary: str
    data: Any = None
    inverse: dict[str, Any] | None = None  # set by reversible tools for the undo journal
    untrusted: bool = False  # True when the output contains external content (web, email, files)


ToolFunc = Callable[[Any], Awaitable[ToolResult]]
UndoFunc = Callable[[dict[str, Any]], Awaitable[str]]
PreviewFunc = Callable[[Any], Awaitable[str | None]]  # what the approval card shows (e.g. a diff)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[BaseModel]
    func: ToolFunc
    risk_tier: RiskTier
    reversible: bool = False
    undo_handler: UndoFunc | None = None
    timeout_s: float = 30.0
    platforms: frozenset[str] = field(default_factory=lambda: frozenset({"win32", "linux", "darwin"}))
    private_data: str | None = None  # what private data the output holds (see PRIVATE_DATA_KINDS)
    preview: PreviewFunc | None = None  # runs before an approval card; never changes anything

    @property
    def meta(self) -> ToolMeta:
        return ToolMeta(self.name, self.risk_tier, self.reversible, self.private_data)

    def definition(self) -> dict[str, Any]:
        """Tool definition in the Messages API shape: name, description, input_schema."""
        return {"name": self.name, "description": self.description,
                "input_schema": self.input_model.model_json_schema()}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        if spec.name in self._tools:
            raise ValueError(f"duplicate tool {spec.name}")
        if spec.reversible and spec.undo_handler is None:
            raise ValueError(f"reversible tool {spec.name} needs an undo handler")
        if spec.private_data is not None and spec.private_data not in PRIVATE_DATA_KINDS:
            raise ValueError(f"tool {spec.name}: unknown private_data kind {spec.private_data!r}")
        self._tools[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def available(self) -> list[ToolSpec]:
        return [t for t in self._tools.values() if sys.platform in t.platforms]

    def definitions(self) -> list[dict[str, Any]]:
        return [t.definition() for t in self.available()]
