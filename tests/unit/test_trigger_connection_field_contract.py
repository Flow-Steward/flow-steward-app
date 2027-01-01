"""Compile-time rules for trigger fields that choose a project connection."""

from __future__ import annotations

import pytest

from core.application.extensions.compiled_manifest_validation import validate_compiled_manifest
from core.application.extensions.trigger_connection_field_contract import (
    validate_trigger_connection_fields,
)
from core.application.workflows.workflow_trigger_catalog import (
    normalize_workflow_trigger_definitions,
)


def _manifest(**field) -> dict:
    return {
        "connection_types": [
            {"connection_type_id": "mail_oauth"},
            {"connection_type_id": "mail_password"},
        ],
        "workflow_triggers": [
            {
                "trigger_type_id": "message_received",
                "provider_key": "acme.mail",
                "display_name": "New message",
                "config_schema": {"type": "object", "required": ["connection_id"]},
                "ui_schema": {
                    "fields": [
                        {"name": "from", "widget_type": "text"},
                        {"name": "connection_id", **field},
                    ]
                },
            }
        ],
    }


def _issues(manifest: dict) -> list[dict]:
    issues: list[dict] = []
    validate_trigger_connection_fields(manifest, issues=issues, manifest_path="extension.yaml")
    return issues


@pytest.mark.parametrize("key", ["widget", "widget_type"])
def test_a_field_of_the_extensions_own_types_passes(key):
    types = ["mail_oauth", "mail_password"]
    assert _issues(_manifest(**{key: "project_connection"}, connection_type_ids=types)) == []


@pytest.mark.parametrize(
    "declared",
    [None, [], "mail_oauth", ["mail_oauth", "mail_oauth"], ["mail_oauth", ""], [1]],
)
def test_a_field_without_a_list_of_types_is_refused(declared):
    issues = _issues(_manifest(widget_type="project_connection", connection_type_ids=declared))

    assert [(issue["code"], issue["field_path"]) for issue in issues] == [
        (
            "trigger_connection_field_invalid",
            "workflow_triggers[0].ui_schema.fields[1].connection_type_ids",
        )
    ]


def test_a_type_the_extension_does_not_declare_is_refused():
    issues = _issues(
        _manifest(widget_type="project_connection", connection_type_ids=["mail_oauth", "other"])
    )

    assert [issue["code"] for issue in issues] == ["trigger_connection_type_unknown"]
    assert issues[0]["message"].endswith(": other")


def test_a_plain_text_connection_id_field_stays_valid():
    assert _issues(_manifest(widget_type="text")) == []
    assert _issues(_manifest()) == []


def test_manifest_validation_reports_the_field():
    manifest = _manifest(widget_type="project_connection", connection_type_ids=["other"])

    codes = {issue["code"] for issue in validate_compiled_manifest(manifest)["errors"]}

    assert "trigger_connection_type_unknown" in codes


def test_the_trigger_catalog_keeps_the_declaration_and_the_help_text():
    manifest = _manifest(
        widget_type="project_connection",
        connection_type_ids=["mail_oauth"],
        help_text="The account to watch.",
    )

    entry = normalize_workflow_trigger_definitions(
        manifest["workflow_triggers"], extension_id="acme.mail"
    )[0]

    assert entry["extension_id"] == "acme.mail"
    assert entry["ui_schema"]["fields"][1] == {
        "name": "connection_id",
        "widget_type": "project_connection",
        "connection_type_ids": ["mail_oauth"],
        "help_text": "The account to watch.",
    }
