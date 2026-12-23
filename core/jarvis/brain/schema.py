"""Turn Pydantic tool schemas into the plain JSON Schema subset Gemini function declarations accept."""

from __future__ import annotations

from typing import Any

ALLOWED_KEYS = frozenset({
    "type", "description", "properties", "required", "enum", "items", "format", "minimum", "maximum",
    "minItems", "maxItems", "minLength", "maxLength", "pattern",
})
_KEPT_FORMATS = frozenset({"date-time", "date", "time"})
_CYCLE_STUB: dict[str, Any] = {"type": "object"}  # where a self-referencing model would recurse forever


def clean_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Inline $ref, collapse optional fields, map const to enum, and drop every unsupported keyword."""
    return _clean(schema, schema.get("$defs", {}), frozenset())


def _merge(target: dict[str, Any], node: dict[str, Any], drop: str) -> dict[str, Any]:
    """The target schema with the node's own keywords (like its description) layered on top."""
    return {**target, **{key: value for key, value in node.items() if key != drop}}


def _clean(node: dict[str, Any], defs: dict[str, Any], seen: frozenset[str]) -> dict[str, Any]:
    ref = node.get("$ref")
    if isinstance(ref, str):
        name = ref.rsplit("/", 1)[-1]
        if name in seen or name not in defs:
            return dict(_CYCLE_STUB)
        return _clean(_merge(defs[name], node, "$ref"), defs, seen | {name})

    for combinator in ("anyOf", "allOf", "oneOf"):
        options = node.get(combinator)
        if isinstance(options, list):
            real = [option for option in options if option.get("type") != "null"]
            # "X | None" becomes plain X. A real union cannot be expressed in the subset: its first
            # member is offered, and the executor still validates whatever the model sends.
            chosen = real[0] if real else {"type": "string"}
            return _clean(_merge(chosen, node, combinator), defs, seen)

    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "const":
            out["enum"] = [value]
        elif key not in ALLOWED_KEYS:
            continue
        elif key == "format":
            if value in _KEPT_FORMATS:
                out[key] = value
        elif key == "properties" and isinstance(value, dict):
            out[key] = {name: _clean(sub, defs, seen) for name, sub in value.items()}
        elif key == "items" and isinstance(value, dict):
            out[key] = _clean(value, defs, seen)
        elif key == "enum" and "enum" in out:
            continue  # a const already set it
        else:
            out[key] = value

    if "required" in out:
        present = out.get("properties", {})
        required = [name for name in out["required"] if name in present]
        if required:
            out["required"] = required
        else:
            del out["required"]
    return out
