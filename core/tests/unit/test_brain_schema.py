from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

from google.genai import types
from pydantic import BaseModel, Field

from jarvis.brain.gemini import function_declarations
from jarvis.brain.schema import ALLOWED_KEYS, clean_schema
from jarvis.storage.db import open_database
from jarvis.tools.apps import register_app_tools
from jarvis.tools.clipboard import register_clipboard_tools
from jarvis.tools.files import register_file_tools
from jarvis.tools.files_more import register_more_file_tools
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.reminders import register_reminder_tools
from jarvis.tools.shell import register_shell_tool
from jarvis.tools.system import register_system_tools
from jarvis.tools.web import register_web_tools


class Inner(BaseModel):
    x: int = Field(ge=0, le=9)


class Sample(BaseModel):
    path: str = Field(description="Where")
    cwd: str | None = Field(default=None, description="Folder")
    mode: Literal["a", "b"] = "a"
    one: Literal["x"] = "x"
    inner: Inner
    maybe_inner: Inner | None = Field(default=None, description="Optional inner")
    where: Path
    names: list[str] = Field(default_factory=list, min_length=1, max_length=5)


class Node(BaseModel):
    """A self-referencing model, so reference inlining has to stop somewhere."""

    label: str
    children: list[Node] = []


def schema_nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every schema node, skipping the name->schema maps under "properties"."""
    yield node
    for child in node.get("properties", {}).values():
        yield from schema_nodes(child)
    if isinstance(node.get("items"), dict):
        yield from schema_nodes(node["items"])


def full_registry() -> ToolRegistry:
    reg = ToolRegistry()
    for register in (register_file_tools, register_more_file_tools, register_app_tools,
                     register_clipboard_tools,
                     register_system_tools, register_web_tools, register_shell_tool):
        register(reg)
    register_reminder_tools(reg, open_database(":memory:"))
    return reg


def test_clean_schema() -> None:
    s = clean_schema(Sample.model_json_schema())
    assert s["properties"]["cwd"] == {"type": "string", "description": "Folder"}
    assert "cwd" not in s.get("required", [])
    assert s["properties"]["mode"]["enum"] == ["a", "b"]
    assert s["properties"]["one"]["enum"] == ["x"]
    assert s["properties"]["inner"]["properties"]["x"] == {"type": "integer", "minimum": 0, "maximum": 9}
    assert s["properties"]["maybe_inner"]["description"] == "Optional inner"
    assert s["properties"]["maybe_inner"]["properties"]["x"]["type"] == "integer"
    assert "format" not in s["properties"]["where"]
    assert s["properties"]["names"] == {"type": "array", "items": {"type": "string"},
                                        "minItems": 1, "maxItems": 5}
    assert sorted(s["required"]) == ["inner", "path", "where"]
    assert all(set(node) <= ALLOWED_KEYS for node in schema_nodes(s))
    assert "$ref" not in json.dumps(s) and "title" not in json.dumps(s)


def test_date_formats_survive_and_required_is_trimmed() -> None:
    s = clean_schema({"type": "object", "required": ["when", "ghost"],
                      "properties": {"when": {"type": "string", "format": "date-time"}}})
    assert s == {"type": "object", "required": ["when"],
                 "properties": {"when": {"type": "string", "format": "date-time"}}}


def test_recursive_model_is_cut_off() -> None:
    s = clean_schema(Node.model_json_schema())
    assert s["properties"]["children"]["type"] == "array"
    assert "$ref" not in json.dumps(s)


def test_every_registered_tool_cleans_to_the_safe_subset() -> None:
    reg = full_registry()
    definitions = reg.definitions()
    assert len(definitions) >= 15
    for definition in definitions:
        cleaned = clean_schema(definition["input_schema"])
        for node in schema_nodes(cleaned):
            assert set(node) <= ALLOWED_KEYS, (definition["name"], set(node) - ALLOWED_KEYS)
        # The SDK's own converter rejects anything outside what Gemini supports.
        types.Schema.from_json_schema(json_schema=types.JSONSchema.model_validate(cleaned),
                                      raise_error_on_unsupported_field=True)
    declarations = function_declarations(definitions)
    assert [d.name for d in declarations] == [d["name"] for d in definitions]


def test_tool_without_inputs_sends_no_parameters() -> None:
    [decl] = function_declarations([{"name": "get_datetime", "description": "Now",
                                     "input_schema": {"type": "object", "properties": {}, "title": "X"}}])
    assert decl.parameters_json_schema is None and decl.description == "Now"
