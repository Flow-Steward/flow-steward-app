"""Refuse arguments that a tool does not have, for every tool of this server.

The SDK drops an unknown argument. A caller that narrows a search by a wrong name then gets
an answer about everything, and nothing says so. What a client adds for itself, such as
progress tokens, travels in ``_meta`` and not among the arguments.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterator, Mapping
from typing import Any

from mcp.types import CallToolResult, TextContent

_REFERENCE = "#/$defs/"
#: So many wrong names one answer lists.
_SHOWN = 10
#: A name that is not there, and those that are.
Unknown = tuple[str, list[str]]


def _forms(schema: Mapping[str, Any], root: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """What a value may be: the schema itself, or each of its alternatives."""
    reference = str(schema.get("$ref") or "")
    if reference.startswith(_REFERENCE):
        yield from _forms(root["$defs"][reference.removeprefix(_REFERENCE)], root)
    elif "anyOf" in schema:
        for form in schema["anyOf"]:
            yield from _forms(form, root)
    else:
        yield schema


def _inside(
    value: Any, form: Mapping[str, Any], root: Mapping[str, Any], path: str
) -> Iterator[Unknown]:
    if isinstance(value, list) and isinstance(form.get("items"), Mapping):
        for index, item in enumerate(value):
            yield from _unknown(item, form["items"], root, f"{path}[{index}]")
    properties = form.get("properties")
    if not isinstance(value, Mapping) or not isinstance(properties, Mapping):
        return
    closed = not path or form.get("additionalProperties") is False
    for name, item in value.items():
        place = f"{path}.{name}" if path else str(name)
        if name in properties:
            yield from _unknown(item, properties[name], root, place)
        elif closed:
            yield place, sorted(properties)


def _unknown(
    value: Any, schema: Mapping[str, Any], root: Mapping[str, Any], path: str = ""
) -> list[Unknown]:
    """Every name the schema does not have, with those it has in that place. An object that
    says it takes other names, such as the fields of a card, takes them. Of several forms the
    one that fits best counts."""
    found = [list(_inside(value, form, root, path)) for form in _forms(schema, root)]
    if isinstance(value, Mapping):
        found = [
            names
            for names, form in zip(found, _forms(schema, root), strict=True)
            if form.get("type") in (None, "object")
        ]
    return min(found, key=len, default=[])


def unknown_arguments(arguments: Mapping[str, Any], schema: Mapping[str, Any]) -> list[Unknown]:
    return _unknown(arguments, schema, schema)


def _message(tool: str, unknown: list[Unknown]) -> str:
    parts = [
        f"{tool} has no argument “{name}”. "
        + (f"It takes: {', '.join(allowed)}." if allowed else "It takes no arguments.")
        for name, allowed in unknown
    ]
    return " ".join([*parts, "Nothing was done. Call it again with these names."])


class McpArgumentsMiddleware:
    """Check the names before the tool runs."""

    def __init__(self, input_schema: Callable[[str], Awaitable[Mapping[str, Any] | None]]) -> None:
        self._input_schema = input_schema

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        params = getattr(ctx, "params", None)
        if getattr(ctx, "method", "") != "tools/call" or not isinstance(params, Mapping):
            return await call_next(ctx)
        tool, arguments = str(params.get("name") or ""), params.get("arguments")
        schema = await self._input_schema(tool) if isinstance(arguments, Mapping) else None
        unknown = unknown_arguments(arguments, schema) if schema and arguments else []
        unknown = unknown[:_SHOWN]
        if not unknown:
            return await call_next(ctx)
        payload = {
            "ok": False,
            "tool": tool,
            "error": {
                "code": "unknown_argument",
                "message": _message(tool, unknown),
                "status_code": 422,
                "details": {
                    "arguments": [{"name": name, "allowed": allowed} for name, allowed in unknown]
                },
            },
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


__all__ = ["McpArgumentsMiddleware", "unknown_arguments"]
