"""Tool registry: each tool is a function with a Pydantic input model plus safety metadata."""

from __future__ import annotations

import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from jarvis.safety.policy import ToolMeta
from jarvis.safety.tiers import RiskTier


@dataclass(frozen=True)
class ToolResult:
    summary: str
    data: Any = None
    inverse: dict[str, Any] | None = None  # set by reversible tools for the undo journal
    untrusted: bool = False  # True when the output contains external content (web, email, files)


ToolFunc = Callable[[Any], Awaitable[ToolResult]]
UndoFunc = Callable[[dict[str, Any]], Awaitable[str]]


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

    @property
    def meta(self) -> ToolMeta:
        return ToolMeta(self.name, self.risk_tier, self.reversible)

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
        if spec.risk_tier is RiskTier.REVERSIBLE and spec.undo_handler is None:
            raise ValueError(f"tier 1 tool {spec.name} needs an undo handler")
        self._tools[spec.name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def available(self) -> list[ToolSpec]:
        return [t for t in self._tools.values() if sys.platform in t.platforms]

    def definitions(self) -> list[dict[str, Any]]:
        return [t.definition() for t in self.available()]
