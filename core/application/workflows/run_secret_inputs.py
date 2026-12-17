"""Connection credentials a run supplies through its secret inputs (ADR 0083).

A connector step's binding may carry ``secret_inputs: {credential field: workflow
input}``. This module owns that shape: the runtime, readiness and launch validation
read it only through here, so a mapping one of them rejects is never ignored by
another. Ignoring one would make the step use the saved credential instead, which
belongs to a different account.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

SECRET_INPUTS_KEY = "secret_inputs"  # pragma: allowlist secret - a key name, not a value
RUN_SUPPLIED_KEY = "run_supplied"

_OAUTH_NAME_PREFIX = "_oauth_"


class SecretInputMappingError(ValueError):
    """``secret_inputs`` is present and is not a map of field names to input names."""


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def secret_input_mapping(binding: Any) -> dict[str, str]:
    """Credential field -> workflow input of one binding; empty when it maps none."""
    raw = _mapping(binding).get(SECRET_INPUTS_KEY)
    if raw is None or raw == {}:
        return {}
    if not isinstance(raw, Mapping):
        raise SecretInputMappingError("secret_inputs must map credential fields to inputs")
    mapped = {_text(field): _text(name) for field, name in raw.items()}
    if len(mapped) != len(raw) or not all(field and name for field, name in mapped.items()):
        raise SecretInputMappingError("secret_inputs must name a field and an input in every row")
    return mapped


def run_supplied_fields(secret_refs: Any) -> tuple[str, ...]:
    """The credential fields a saved connection expects from the run."""
    raw = _mapping(secret_refs).get(RUN_SUPPLIED_KEY)
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(sorted({_text(item) for item in raw} - {""}))


def without_secret_fields(secret_refs: Any, fields: Iterable[str]) -> dict[str, Any]:
    """*secret_refs* with the saved references of *fields* left out, so nothing reads them."""
    dropped = set(fields)
    remaining = dict(_mapping(secret_refs))
    refs = remaining.get("refs")
    if isinstance(refs, Mapping):
        remaining["refs"] = {name: ref for name, ref in refs.items() if name not in dropped}
    provider = remaining.get("provider_secrets")
    if isinstance(provider, Mapping) and isinstance(provider.get("keys"), Mapping):
        remaining["provider_secrets"] = {
            **provider,
            "keys": {name: key for name, key in provider["keys"].items() if name not in dropped},
        }
    return remaining


def connection_secret_schema_fields(contract: Any, connection_type: str) -> frozenset[str] | None:
    """Static credential fields a connection type declares; None when a run cannot supply any.

    An OAuth type answers None: the grant lifecycle owns its tokens.
    """
    titles = _secret_schema_titles(contract, connection_type)
    return None if titles is None else frozenset(titles)


def connection_secret_schema_titles(contract: Any, connection_type: str) -> dict[str, str]:
    """The same fields with their readable names, in the declared order."""
    return _secret_schema_titles(contract, connection_type) or {}


def _secret_schema_titles(contract: Any, connection_type: str) -> dict[str, str] | None:
    from core.application.extensions.oauth_contract import contract_section

    payload = _mapping(contract)
    for descriptor in (payload, _mapping(payload.get("compiled_manifest"))):
        for row in contract_section(dict(descriptor), "connection_types"):
            if _text(row.get("connection_type_id")) != _text(connection_type):
                continue
            if _text(_mapping(row.get("auth")).get("type")).lower() == "oauth2":
                return None
            properties = _mapping(_mapping(row.get("secret_schema")).get("properties"))
            return {
                _text(name): _text(_mapping(schema).get("title")) or _text(name)
                for name, schema in properties.items()
                if _text(name) and not _text(name).startswith(_OAUTH_NAME_PREFIX)
            }
    return None


def step_binding(step: Any) -> Mapping[str, Any]:
    """The binding the runtime reads for a connector step."""
    row = _mapping(step)
    config = _mapping(_mapping(row.get("override")).get("connector"))
    for owner in (row, config):
        for key in ("connection_binding_jsonb", "connection_binding"):
            if isinstance(owner.get(key), Mapping) and owner[key]:
                return owner[key]
    return {}


def connection_secret_input_names(steps: Any) -> frozenset[str]:
    """Workflow inputs any step uses as a connection credential."""
    names: set[str] = set()
    for step in steps if isinstance(steps, (list, tuple)) else []:
        row = (
            step
            if isinstance(step, Mapping)
            else {
                "connection_binding_jsonb": getattr(step, "connection_binding_jsonb", None),
                "override": getattr(step, "override", None),
            }
        )
        try:
            names.update(secret_input_mapping(step_binding(row)).values())
        except SecretInputMappingError:
            continue
    return frozenset(names)


def _issue(code: str, message: str, path: str) -> dict[str, str]:
    return {"code": code, "message": message, "path": path, "severity": "error"}


def secret_input_issues(
    *,
    binding: Any,
    contract: Any,
    connection: Any,
    expected_inputs: Any,
    step_path: str,
) -> list[dict[str, str]]:
    """Why a step's run-supplied credentials cannot work, checked before any run.

    *connection* is None for a step that reads a slot: the project chooses it
    later, and the runtime checks its type again.
    """
    path = f"{step_path}.connection_binding_jsonb.{SECRET_INPUTS_KEY}"
    try:
        mapping = secret_input_mapping(binding)
    except SecretInputMappingError as exc:
        return [_issue("workflow.connection_secret_inputs_invalid", str(exc), path)]
    row = _mapping(connection)
    expected = row.get("run_supplied_secret_fields")
    unmapped = sorted(set(run_supplied_fields({RUN_SUPPLIED_KEY: expected})) - set(mapping))
    if unmapped:
        return [
            _issue(
                "workflow.connection_secret_input_required",
                "This connection expects its credentials from the run. Choose the workflow "
                f"input that supplies: {', '.join(unmapped)}.",
                path,
            )
        ]
    if not mapping:
        return []
    if connection is not None:
        declared = connection_secret_schema_fields(contract, _text(row.get("connection_type")))
        if declared is None:
            return [
                _issue(
                    "workflow.connection_secret_inputs_unsupported",
                    "The credentials of this connection cannot come from the run.",
                    path,
                )
            ]
        unknown = sorted(set(mapping) - declared)
        if unknown:
            return [
                _issue(
                    "workflow.connection_secret_field_unknown",
                    f"The connection has no credential field: {', '.join(unknown)}.",
                    path,
                )
            ]
    inputs = {
        _text(item.get("name")): item
        for item in (expected_inputs if isinstance(expected_inputs, (list, tuple)) else [])
        if isinstance(item, Mapping)
    }
    for field, name in sorted(mapping.items()):
        declared_input = inputs.get(name)
        if declared_input is None or _text(declared_input.get("type")).lower() != "secret":
            return [
                _issue(
                    "workflow.connection_secret_input_missing",
                    f"'{field}' is supplied by input '{name}', which is not a secret input "
                    "of this workflow.",
                    f"{path}.{field}",
                )
            ]
        if _text(declared_input.get("default_secret_ref")):
            return [
                _issue(
                    "workflow.connection_secret_input_has_default",
                    f"Input '{name}' has a stored value, so a run cannot supply it. Remove the "
                    "stored value, or save it in the connection.",
                    f"{path}.{field}",
                )
            ]
    return []


__all__ = [
    "RUN_SUPPLIED_KEY",
    "SECRET_INPUTS_KEY",
    "SecretInputMappingError",
    "connection_secret_input_names",
    "connection_secret_schema_fields",
    "connection_secret_schema_titles",
    "run_supplied_fields",
    "secret_input_issues",
    "secret_input_mapping",
    "step_binding",
    "without_secret_fields",
]
