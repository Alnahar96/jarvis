"""Convert Pydantic JSON schemas into compact schemas for tool declarations."""

from __future__ import annotations

from typing import Any

_DROP_KEYS = {"title", "default", "examples"}


def compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Drop presentation-only keys and inline local $defs (fewer tokens, wider provider support)."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node and isinstance(node["$ref"], str) and node["$ref"].startswith("#/$defs/"):
                return walk(defs.get(node["$ref"].split("/")[-1], {}))
            result = {}
            for key, value in node.items():
                if key in _DROP_KEYS or key == "$defs":
                    continue
                if key == "properties" and isinstance(value, dict):
                    # keys of "properties" are parameter NAMES (e.g. a parameter called "title"), keep them all
                    result[key] = {name: walk(sub) for name, sub in value.items()}
                else:
                    result[key] = walk(value)
            return result
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node

    result = walk(schema)
    result.setdefault("type", "object")
    result.setdefault("properties", {})
    return result
