"""Compile-time rules for workflow trigger fields that choose a project connection."""

from __future__ import annotations

from typing import Any

from core.application.extensions.query_connection_contract import (
    declared_connection_type_ids,
    own_connection_type_ids,
)
from core.infrastructure.extension_runtime.extension_runtime_validation import (
    _as_dict,
    _as_list,
    _issue,
)

#: The trigger field widget the workflow form shows as a list of project connections.
PROJECT_CONNECTION_WIDGET = "project_connection"


def _widget(field: dict[str, Any]) -> str:
    return str(field.get("widget") or field.get("widget_type") or "").strip().lower()


def validate_trigger_connection_fields(
    compiled_manifest: dict[str, Any],
    *,
    issues: list[dict],
    manifest_path: str,
) -> None:
    """Report connection fields that name no connection type or a foreign one.

    Every other field, a plain text connection ID included, is left as it is.
    """
    own_types = own_connection_type_ids(compiled_manifest)
    for trigger_idx, trigger in enumerate(_as_list(compiled_manifest.get("workflow_triggers"))):
        ui_schema = _as_dict(_as_dict(trigger).get("ui_schema"))
        for field_idx, raw_field in enumerate(_as_list(ui_schema.get("fields"))):
            field = _as_dict(raw_field)
            if _widget(field) != PROJECT_CONNECTION_WIDGET:
                continue
            type_ids = declared_connection_type_ids(
                {"connection_type_ids": field.get("connection_type_ids")}
            )
            unknown = [type_id for type_id in type_ids or () if type_id not in own_types]
            if type_ids is not None and not unknown:
                continue
            issues.append(
                _issue(
                    severity="error",
                    code=(
                        "trigger_connection_type_unknown"
                        if unknown
                        else "trigger_connection_field_invalid"
                    ),
                    message=(
                        "A project_connection trigger field names connection types this "
                        f"extension does not declare: {', '.join(unknown)}"
                        if unknown
                        else "A project_connection trigger field needs connection_type_ids: "
                        "a non-empty list of unique connection type ids"
                    ),
                    file_path=manifest_path,
                    field_path=(
                        f"workflow_triggers[{trigger_idx}].ui_schema.fields[{field_idx}]"
                        ".connection_type_ids"
                    ),
                )
            )


__all__ = ["PROJECT_CONNECTION_WIDGET", "validate_trigger_connection_fields"]
