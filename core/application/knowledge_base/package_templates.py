"""Structures an extension offers for a new base (ADR 0086 §13).

A structure is types with their fields, and categories: no cards. Nothing is chosen for the
administrator, and the base made from one is an ordinary base of the company. It keeps no
tie to the extension.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.application.knowledge_base.access import MANAGE_PERMISSION, require_permission
from core.application.knowledge_base.models import FieldError, validation_failed
from core.application.knowledge_base.package_format import BaseTemplate, read_template
from core.application.knowledge_base.storage import KnowledgeStorage, Row, StorageSession
from core.application.management.errors import ServiceNotFoundError
from core.application.management.scope import ScopeContext


def _offered(storage: KnowledgeStorage, scope: ScopeContext) -> list[tuple[Row, BaseTemplate]]:
    found = []
    for row in storage.package_templates(str(scope.account_id)):
        template, problems = read_template(row["projection_jsonb"] or {})
        if not problems:
            found.append((row, template))
    return found


def list_templates(session: StorageSession, scope: ScopeContext) -> list[dict[str, Any]]:
    """What an administrator can start a new base from. Nothing is chosen for them."""
    require_permission(scope, MANAGE_PERMISSION)
    with session() as storage:
        offered = _offered(storage, scope)
    return [
        {
            "extension_id": row["extension_id"],
            "template_id": row["template_id"],
            "publisher": row["publisher"],
            "name": template.name,
            "description": template.description,
            "kind": template.kind,
            "types": [
                {"name": item.name, "fields": [field.label for field in item.fields]}
                for item in template.types
            ],
            "categories": list(template.categories),
        }
        for row, template in offered
    ]


def chosen_template(
    storage: KnowledgeStorage, scope: ScopeContext, wanted: Any
) -> BaseTemplate | None:
    """The structure named by a request to create a base, or none."""
    if not wanted:
        return None
    if not isinstance(wanted, Mapping):
        raise validation_failed(
            [FieldError("template", "invalid", "Choose a structure from the list")],
            code="knowledge_base_invalid",
        )
    named = (str(wanted.get("extension_id") or ""), str(wanted.get("template_id") or ""))
    for row, template in _offered(storage, scope):
        if (row["extension_id"], row["template_id"]) == named:
            return template
    message = "This structure is not available any more. Choose another one, or none"
    raise ServiceNotFoundError(
        message, payload={"error": message, "code": "knowledge_template_not_found"}
    )


__all__ = ["chosen_template", "list_templates"]
