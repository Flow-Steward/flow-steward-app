"""What a caller who may not see rows learns from a failed query.

A database quotes the data it could not use: `invalid input syntax for type integer:
"anna@example.com"`. The reason is still needed to correct the query, so the known ones are
told in words of our own, and a name is repeated only when the query itself contains it.
"""

from __future__ import annotations

import re
from typing import Any

_QUOTED_RE = re.compile(r"[\"'`\[]([^\"'`\[\]]{1,128})[\"'`\]]")
#: Marks around which a database puts a value. A message with one of them is not repeated.
_MAY_QUOTE_DATA_RE = re.compile(r"[\"'`:=()<>\[\]{}@\d]")

_REASONS = (
    (r"\b(column|field|identifier)\b.*(not exist|unknown|invalid|not found)", "column"),
    (r"(unknown|invalid|no such|unrecognized) (column|field|identifier|name)", "column"),
    (r"(relation|table|view|object|collection)\b.*(not exist|unknown|not found)", "table"),
    (r"(unknown|invalid|no such) (relation|table|view|object|collection)", "table"),
    (r"function\b.*(not exist|unknown|not found)|(unknown|no such) function", "function"),
    (r"syntax error|error in your sql syntax|incorrect syntax", "syntax"),
    (r"group by", "group"),
    (r"permission denied|access denied|not authorized|insufficient privilege", "permission"),
    (r"timed? ?out|statement timeout|cancell?ing statement", "time"),
    (r"division by zero|divide by zero", "zero"),
    (r"limit exceeds", "limit"),
    (
        r"invalid input|out of range|convert|conversion|cast\b|parse|not recognized|overflow"
        r"|bad \w+ value|incorrect \w+ value|invalid \w+ value",
        "value",
    ),
)
_WORDS = {
    "column": "The query names a column that does not exist",
    "table": "The query names a table that does not exist",
    "function": "The query uses a function this database does not have",
    "syntax": "The query has a syntax error",
    "group": "A column is neither grouped nor totalled: check GROUP BY",
    "permission": "The connection may not read this data",
    "time": "The query took too long. Narrow it or shorten its period",
    "zero": "The query divides by zero for some rows. Use NULLIF",
    "limit": "The LIMIT of the query is above the rows this connection may return",
    "value": (
        "A value of the data or of a parameter does not have the type the query expects. "
        "Check the types and the conversions"
    ),
}
_NAMED = {"column", "table", "function", "syntax"}
_OTHER = (
    "The database refused the query. An administrator sees the full message when trying it in "
    "the browser"
)


def _message(text: str, written: str) -> str:
    lowered = text.lower()
    kind = next((name for pattern, name in _REASONS if re.search(pattern, lowered)), "")
    if not kind:
        return text if text and not _MAY_QUOTE_DATA_RE.search(text) else f"{_OTHER}."
    words = _WORDS[kind]
    if kind in _NAMED:
        for name in _QUOTED_RE.findall(text):
            if name.lower() in written:
                return f"{words}: {name}."
    return f"{words}."


#: Said by the platform itself, without anything of the database.
_OWN_CODES = frozenset({"extension_timeout", "extension_invocation_failed"})


def reasons_without_data(errors: Any, query: dict[str, Any]) -> list[dict[str, str]]:
    """The errors of a query for a caller who does not see its rows."""
    definition = query.get("query_definition_jsonb")
    written = str(definition.get("sql") or "").lower() if isinstance(definition, dict) else ""
    told = []
    for error in errors if isinstance(errors, list) else []:
        row = error if isinstance(error, dict) else {"message": str(error)}
        code = str(row.get("code") or "")
        if code in _OWN_CODES:
            told.append({"code": code, "message": str(row.get("message") or "")})
            continue
        told.append(
            {
                "code": code if re.fullmatch(r"[a-z][a-z0-9_.]{0,79}", code) else "query_failed",
                "message": _message(str(row.get("message") or "").strip(), written),
            }
        )
    return told


__all__ = ["reasons_without_data"]
