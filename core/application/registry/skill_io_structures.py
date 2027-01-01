"""The structure a skill describes for one of its own JSON or list fields.

A structure is written on the skill's input or output as ``schema`` (JSON
Schema) and stored as a data contract that belongs to that one field. Its id is
derived from the skill and the field, so two skills that both return ``result``
never share or overwrite each other's structure. It is edited only through the
skill, is removed with its field, and is never linked from another record.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any

OWN_STRUCTURE_KIND = "skill_io"
OWN_STRUCTURE_PREFIX = "skill_io:"
MAX_STRUCTURE_BYTES = 64_000
_KIND_BY_TYPE = {"json": "json", "object": "json", "list": "list", "array": "list"}
_SCHEMA_TYPE_BY_KIND = {"json": "object", "list": "array"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def structure_kind(field_type: Any) -> str:
    """``json`` or ``list`` for a field that can carry a structure, else empty."""
    return _KIND_BY_TYPE.get(_text(field_type).lower(), "")


def own_structure_id(skill_id: str, io_kind: str, field_name: str) -> str:
    return f"{OWN_STRUCTURE_PREFIX}{skill_id}:{io_kind}:{field_name}"


def is_own_structure_id(contract_id: Any) -> bool:
    return _text(contract_id).startswith(OWN_STRUCTURE_PREFIX)


def _belongs_to_skill(contract_id: str, skill_id: str) -> bool:
    return any(
        contract_id.startswith(own_structure_id(skill_id, io_kind, ""))
        for io_kind in ("input", "output")
    )


def _external_reference(value: Any) -> str:
    """The first ``$ref`` that leaves the document; validating it would fetch it."""
    if isinstance(value, Mapping):
        reference = value.get("$ref")
        if isinstance(reference, str) and not reference.startswith("#"):
            return reference
        value = value.values()
    elif not isinstance(value, list):
        return ""
    return next((found for item in value if (found := _external_reference(item))), "")


def structure_problem(field_type: Any, schema: Any) -> str:
    """Why *schema* cannot describe a field of this type, or an empty string."""
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError

    kind = structure_kind(field_type)
    if not kind:
        return "only JSON and list fields can have a structure"
    if not isinstance(schema, dict):
        return "the structure must be a JSON Schema object"
    expected = _SCHEMA_TYPE_BY_KIND[kind]
    if schema.get("type") != expected:
        return f"a {kind} field needs a structure with type '{expected}'"
    try:
        if len(json.dumps(schema, allow_nan=False).encode()) > MAX_STRUCTURE_BYTES:
            return "the structure is too large"
    except (TypeError, ValueError):
        return "the structure must contain only JSON values"
    if reference := _external_reference(schema):
        return f"the structure refers to '{reference}'; only references inside it are allowed"
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return f"the structure is not a valid JSON Schema: {exc.message}"
    return ""


def in_required_order(schema: Any) -> Any:
    """The schema with the properties of every object in the order of its ``required``.

    The database does not keep the order of keys, but it keeps the order of a list.
    Providers answer in the order of the properties, so the author's order matters.
    """
    if not isinstance(schema, dict):
        return schema
    ordered = dict(schema)
    properties = ordered.get("properties")
    if isinstance(properties, dict):
        required = ordered.get("required")
        first = [
            name
            for name in (required if isinstance(required, list) else [])
            if isinstance(name, str) and name in properties
        ]
        ordered["properties"] = {
            name: in_required_order(properties[name])
            for name in dict.fromkeys([*first, *properties])
        }
    if "items" in ordered:
        ordered["items"] = in_required_order(ordered["items"])
    if isinstance(ordered.get("anyOf"), list):
        ordered["anyOf"] = [in_required_order(variant) for variant in ordered["anyOf"]]
    return ordered


def problem_location(problem: Any) -> str:
    """Where a value breaks its structure: field names only, never the value itself."""
    path = "".join(
        f"[{part}]" if isinstance(part, int) else f".{part}" for part in problem.absolute_path
    ).lstrip(".")
    where = f" at '{path}'" if path else ""
    if problem.validator == "required" and isinstance(problem.instance, dict):
        missing = [str(key) for key in problem.validator_value if key not in problem.instance]
        where += f": missing {', '.join(missing)}"
    return where


def _accepts_null(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False
    declared = schema.get("type")
    return (
        declared == "null"
        or (isinstance(declared, list) and "null" in declared)
        or any(_accepts_null(variant) for variant in schema.get("anyOf") or [])
    )


def received_structure(schema: Any) -> Any:
    """The structure of an input as a received value is held to it.

    A model is told exactly what to return. The sender of an input is another step or
    a system that knows nothing of this skill, so a key the structure does not name is
    no error, and a field that may be ``null`` may also be left out.
    """
    if not isinstance(schema, dict):
        return schema
    received = dict(schema)
    if received.get("additionalProperties") is False:
        del received["additionalProperties"]
    properties = received.get("properties")
    if isinstance(properties, dict):
        if isinstance(received.get("required"), list):
            received["required"] = [
                name for name in received["required"] if not _accepts_null(properties.get(name))
            ]
        received["properties"] = {
            name: received_structure(value) for name, value in properties.items()
        }
    definitions = received.get("$defs")
    if isinstance(definitions, dict):
        received["$defs"] = {name: received_structure(value) for name, value in definitions.items()}
    if "items" in received:
        received["items"] = received_structure(received["items"])
    for key in ("anyOf", "allOf"):
        if isinstance(received.get(key), list):
            received[key] = [received_structure(variant) for variant in received[key]]
    return received


def input_value_problem(name: str, schema: Mapping[str, Any], value: Any) -> str:
    """Why *value* does not fit the structure of input *name*, or an empty string."""
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import best_match

    if isinstance(value, str):
        # A text output, a form or a webhook hands JSON over as text.
        try:
            value = json.loads(value)
        except ValueError:
            return f"Invalid input '{name}': it is not valid JSON"
    problem = best_match(Draft202012Validator(received_structure(schema)).iter_errors(value))
    return f"Invalid input '{name}'{problem_location(problem)}" if problem else ""


def own_structure_reference_problem(skill_id: str, contract_id: Any) -> str:
    """Another skill's structure is private to it and cannot be linked by id."""
    reference = _text(contract_id)
    if is_own_structure_id(reference) and not _belongs_to_skill(reference, skill_id):
        return f"'{reference}' belongs to another skill; send its structure as schema instead"
    return ""


def resolve_own_structures(
    skill_id: str,
    io_kind: str,
    rows: Iterable[Mapping[str, Any]],
    read_contract: Callable[[str], Mapping[str, Any] | None],
) -> list[dict[str, Any]]:
    """Rows ready to store: each own structure is on its row and has the row's own id.

    The structure comes from ``schema``, else from the ``contract_schema`` a stored
    or historical row carries, else from the contract the row names. The last case
    covers a renamed field, whose row still names the structure under its old name.
    """
    resolved: list[dict[str, Any]] = []
    for source in rows:
        row = dict(source)
        schema = row.pop("schema", None) or None
        contract_id = _text(row.get("contract_id"))
        if not schema and is_own_structure_id(contract_id):
            schema = row.get("contract_schema")
            if not schema:
                if problem := own_structure_reference_problem(skill_id, contract_id):
                    raise ValueError(problem)
                stored = read_contract(contract_id) or {}
                schema = stored.get("schema_json")
            row["contract_id"] = None
        if schema and structure_kind(row.get("type")):
            row["schema"] = schema
            row["contract_id"] = own_structure_id(skill_id, io_kind, _text(row.get("name")))
        resolved.append(row)
    return resolved


def write_own_structures(
    cur: Any, skill_id: str, io_kind: str, rows: Iterable[Mapping[str, Any]]
) -> None:
    """Upsert the structures of rows prepared by :func:`resolve_own_structures`."""
    for row in rows:
        if not row.get("schema"):
            continue
        name = _text(row.get("name"))
        cur.execute(
            """INSERT INTO registry_data_contracts
               (contract_id, display_name, description, kind, schema_json, enabled, tags,
                projection_mode, derived_from_kind, derived_from_ref, sync_status)
               VALUES (%s, %s, %s, %s, %s, true, '{}', 'manual', %s, %s, 'active')
               ON CONFLICT (contract_id) DO UPDATE SET
                   display_name = EXCLUDED.display_name,
                   description = EXCLUDED.description,
                   kind = EXCLUDED.kind,
                   schema_json = EXCLUDED.schema_json,
                   enabled = true,
                   deleted_at = NULL""",
            (
                row["contract_id"],
                name.replace("_", " ").strip().title() or name,
                _text(row.get("description")),
                structure_kind(row.get("type")),
                json.dumps(row["schema"]),
                OWN_STRUCTURE_KIND,
                f"{skill_id}:{io_kind}:{name}",
            ),
        )


def delete_unused_own_structures(cur: Any) -> None:
    """Remove own structures whose field, or whole skill, no longer exists."""
    cur.execute(
        """DELETE FROM registry_data_contracts dc
           WHERE dc.derived_from_kind = %s
             AND NOT EXISTS (SELECT 1 FROM registry_skill_outputs o
                             WHERE o.contract_id = dc.contract_id)
             AND NOT EXISTS (SELECT 1 FROM registry_skill_inputs i
                             WHERE i.contract_id = dc.contract_id)""",
        (OWN_STRUCTURE_KIND,),
    )


def keep_own_structures(
    rows: Iterable[Mapping[str, Any]], stored: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Rows from a client that cannot send structures, with the stored ones kept.

    A field keeps its structure while its name and kind stay the same.
    """
    own = {
        (_text(row.get("name")), structure_kind(row.get("type"))): _text(row.get("contract_id"))
        for row in stored
        if is_own_structure_id(row.get("contract_id"))
    }
    kept: list[dict[str, Any]] = []
    for source in rows:
        row = dict(source)
        contract_id = own.get((_text(row.get("name")), structure_kind(row.get("type"))))
        if contract_id and not row.get("contract_id") and not row.get("schema"):
            row["contract_id"] = contract_id
        kept.append(row)
    return kept


def public_io_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Stored rows as a client reads them: an own structure is the row's ``schema``.

    What a client reads can be sent back unchanged. A linked shared contract stays
    a ``contract_id`` with its ``contract_schema`` for display only.
    """
    public: list[dict[str, Any]] = []
    for source in rows:
        row = dict(source)
        if is_own_structure_id(row.get("contract_id")) and row.get("contract_schema"):
            row["schema"] = in_required_order(row["contract_schema"])
        public.append(row)
    return public


__all__ = [
    "MAX_STRUCTURE_BYTES",
    "OWN_STRUCTURE_KIND",
    "OWN_STRUCTURE_PREFIX",
    "delete_unused_own_structures",
    "in_required_order",
    "input_value_problem",
    "is_own_structure_id",
    "keep_own_structures",
    "own_structure_id",
    "own_structure_reference_problem",
    "problem_location",
    "public_io_rows",
    "received_structure",
    "resolve_own_structures",
    "structure_kind",
    "structure_problem",
    "write_own_structures",
]
