"""A connection credential supplied with the run (ADR 0083).

Every case here guards one way a run could end up acting in another account: the
saved credential used in place of a supplied one, or one account's session, state
or half of its credentials reaching another.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.application.auth.secrets import encrypt_secret
from core.application.management.errors import ServiceValidationError
from core.application.orchestration.run_supplied_credentials import (
    RunCredentialError,
    resolve_run_credentials,
)
from core.application.registry.workflow_contract import interface_from_definition
from core.application.registry.workflow_contract_service import WorkflowInterfaceService
from core.application.workflows.extension_connection_validation import (
    validate_extension_connector_step,
)
from core.application.workflows.run_secret_inputs import (
    connection_secret_input_names,
    without_secret_fields,
)
from core.infrastructure.security.secret_reference import (
    SecretReference,
    inline_secret_ref_fingerprint,
)

SAVED = "saved-owner-token"
CONNECTION_TYPES = [
    {
        "connection_type_id": "provider",
        "secret_schema": {
            "type": "object",
            "properties": {"api_token": {"type": "string"}, "api_secret": {"type": "string"}},
        },
    },
    {
        "connection_type_id": "provider_oauth",
        "auth": {"type": "oauth2"},
        "secret_schema": {"type": "object", "properties": {"api_token": {"type": "string"}}},
    },
]


def _supplied(name: str, value: str) -> dict:
    return SecretReference(name=name, ciphertext=encrypt_secret(value)).to_wire()


def _state(**inputs) -> dict:
    return {
        "job_id": 13,
        "workflow_id": "wf.sell",
        "account_id": "acc_alpha",
        "project_id": "project_alpha",
        "inputs": inputs,
        "_workflow_secret_ref_fingerprints": [
            fingerprint
            for value in inputs.values()
            if (fingerprint := inline_secret_ref_fingerprint(value))
        ],
    }


def _run(
    inputs: dict,
    *,
    secret_inputs=None,
    connection_type: str = "provider",
    secret_refs: dict | None = None,
    saved: dict | None = None,
    response: dict | None = None,
) -> SimpleNamespace:
    """Run one extension step; only the database reads and the process are replaced."""
    from core.application.orchestration.connector_step_runtime import execute_connector_step

    bl = MagicMock()
    saved = {"api_token": SAVED} if saved is None else saved
    bl.get_project_connection.return_value = {
        "connection_id": "conn_1",
        "account_id": "acc_alpha",
        "project_id": "project_alpha",
        "connection_type": connection_type,
        "credential_revision": 1,
        "enabled": True,
        "extension_id": "acme.provider",
        "extension_install_id": "pi_1",
        "connection_config": {"base_url": "https://api.example.test"},
        "secret_refs": secret_refs or {"refs": {name: f"key:{name}" for name in saved}},
    }

    def resolve(_bl, *, secret_refs, **_kwargs):
        return {name: saved[name] for name in (secret_refs or {}).get("refs") or {}}

    extension = {
        "runtime": {"contract_version": "extension_host_v2"},
        "extension_key": "acme.provider",
        "action_definitions": [{"action_id": "send"}],
        "compiled_manifest": {"connection_types": CONNECTION_TYPES},
    }
    binding = {"connection_id": "conn_1"}
    if secret_inputs is not None:
        binding["secret_inputs"] = secret_inputs
    management = "core.application.management"
    runtime = "core.infrastructure.extension_runtime"
    with (
        patch(
            "core.application.registry.registry_manager.RegistryManager.instance",
            return_value=SimpleNamespace(tools=SimpleNamespace(get_tool=lambda _id: None)),
        ),
        patch(
            f"{runtime}.extension_runtime_helpers.resolve_extension_runtime_record",
            return_value=(extension, bl),
        ),
        patch(
            f"{management}.project_connection_secrets.resolve_connection_secrets",
            side_effect=resolve,
        ) as resolve_secrets,
        patch(
            f"{management}.project_connection_sessions.get_connection_session",
            return_value={"payload": {"access_token": "owner-session"}},
        ) as get_session,
        patch(
            f"{management}.project_connection_sessions.upsert_connection_session"
        ) as save_session,
        patch(
            f"{runtime}.extension_runtime.run_extension_action",
            return_value={"status": "succeeded", "response": response or {"ok": True}},
        ) as run_action,
        patch(f"{runtime}.extension_invocation_audit.log_host_extension_invocation") as log,
    ):
        result = execute_connector_step(
            step={
                "step_kind": "connector",
                "connector_id": "acme.provider.send",
                "connector_install_id": "pi_1",
                "connection_binding_jsonb": binding,
                "input_mapping_jsonb": {"record_id": "a"},
            },
            state=_state(**inputs),
        )
    called = run_action.call_args
    return SimpleNamespace(
        result=result,
        called=called is not None,
        connection=called.kwargs["target"]["connection"] if called else {},
        resolve_secrets=resolve_secrets,
        get_session=get_session,
        save_session=save_session,
        logged=repr(log.call_args),
    )


def test_two_runs_of_one_connection_each_send_their_own_credential() -> None:
    mapping = {"api_token": "user_key"}
    first = _run({"user_key": _supplied("user_key", "token-anna")}, secret_inputs=mapping)
    second = _run({"user_key": _supplied("user_key", "token-boris")}, secret_inputs=mapping)

    assert first.connection["secrets"] == {"api_token": "token-anna"}
    assert second.connection["secrets"] == {"api_token": "token-boris"}
    assert first.connection["config"] == {"base_url": "https://api.example.test"}
    assert first.result["credential_source"] == "run"
    # The saved value was not read for a run that brought its own.
    assert first.resolve_secrets.call_args.kwargs["secret_refs"] == {"refs": {}}
    assert "token-anna" not in repr(first.result)
    assert "token-anna" not in first.logged


def test_a_run_without_the_credential_uses_the_saved_one() -> None:
    run = _run({}, secret_inputs={"api_token": "user_key"})

    assert run.connection["secrets"] == {"api_token": SAVED}
    assert run.result["credential_source"] == "connection"


def test_a_step_without_a_mapping_is_unchanged() -> None:
    run = _run({"user_key": _supplied("user_key", "token-anna")})

    assert run.connection["secrets"] == {"api_token": SAVED}
    assert run.connection["session"]["payload"] == {"access_token": "owner-session"}
    assert "credential_source" not in run.result


def test_neither_credential_stops_the_step_before_the_call() -> None:
    run = _run({}, secret_inputs={"api_token": "user_key"}, saved={})

    assert run.called is False
    assert run.result["ok"] is False
    assert "connection_run_secret_missing" in repr(run.result)


def test_the_saved_session_and_state_are_not_shared_with_a_supplied_credential() -> None:
    run = _run(
        {"user_key": _supplied("user_key", "token-anna")},
        secret_inputs={"api_token": "user_key"},
        response={
            "ok": True,
            "session_update": {"payload": {"access_token": "anna-session"}},
            "result": {"project_state_updates": [{"key": "cursor", "value": 1}]},
            "host_mutations": [{"kind": "connection_secret", "value": "anna-refresh"}],
        },
    )

    assert run.result["ok"] is True
    assert run.connection["session"] == {}
    run.get_session.assert_not_called()
    run.save_session.assert_not_called()
    assert "anna-session" not in repr(run.result)
    assert "anna-refresh" not in repr(run.result)


@pytest.mark.parametrize(
    ("kwargs", "inputs", "code"),
    [
        (
            {
                "secret_inputs": {
                    "api_token": "user_key",
                    "api_secret": "user_secret",  # pragma: allowlist secret - input name
                }
            },
            {"user_key": "token-anna"},
            "connection_run_secret_incomplete",
        ),
        (
            {"secret_inputs": {"api_tokn": "user_key"}},
            {"user_key": "token-anna"},
            "connection_run_secret_field_unknown",
        ),
        (
            {"secret_inputs": {"api_tokn": "user_key"}},
            {},
            "connection_run_secret_field_unknown",
        ),
        (
            {"secret_inputs": {"api_token": "user_key"}, "connection_type": "provider_oauth"},
            {"user_key": "token-anna"},
            "connection_run_secret_unsupported",
        ),
        ({"secret_inputs": ["api_token"]}, {}, "connection_secret_inputs_invalid"),
        (
            {"secret_inputs": {"api_token": "user_key"}},
            {"user_key": "   "},
            "connection_run_secret_blank",
        ),
        (
            # The owner said the credential comes with each run, so a saved one is no answer.
            {"secret_refs": {"refs": {"api_token": "key"}, "run_supplied": ["api_token"]}},
            {},
            "connection_run_secret_missing",
        ),
    ],
)
def test_an_unusable_mapping_never_falls_back_to_the_saved_credential(kwargs, inputs, code) -> None:
    run = _run({name: _supplied(name, value) for name, value in inputs.items()}, **kwargs)

    assert run.called is False
    assert code in repr(run.result)
    assert "token-anna" not in repr(run.result)


@pytest.mark.parametrize(
    "value",
    ["plain-text", SecretReference(name="user_key", ref_key="account:stored-secret").to_wire()],
)
def test_only_a_value_the_caller_supplied_is_accepted(value) -> None:
    with pytest.raises(RunCredentialError, match="not_supplied_by_caller"):
        resolve_run_credentials(
            {"secret_inputs": {"api_token": "user_key"}}, _state(user_key=value)
        )


def test_a_reference_the_host_did_not_record_is_refused() -> None:
    state = _state(user_key=_supplied("user_key", "token-anna"))
    state["_workflow_secret_ref_fingerprints"] = []

    with pytest.raises(RunCredentialError, match="unreadable"):
        resolve_run_credentials({"secret_inputs": {"api_token": "user_key"}}, state)


def test_saved_references_of_mapped_fields_are_removed_from_both_stores() -> None:
    refs = {
        "refs": {"api_token": "a", "other": "b"},
        "catalog": {"other": "c"},
        "provider_secrets": {"provider": "vault", "keys": {"api_token": "x", "other": "y"}},
    }

    assert without_secret_fields(refs, {"api_token"}) == {
        "refs": {"other": "b"},
        "catalog": {"other": "c"},
        "provider_secrets": {"provider": "vault", "keys": {"other": "y"}},
    }
    assert refs["refs"]["api_token"] == "a"


# --- before the run -------------------------------------------------------------


def _readiness(
    *,
    secret_inputs=None,
    inputs: list[dict] | None = None,
    connection_type: str = "provider",
    run_supplied: list[str] | None = None,
    slot: bool = False,
) -> list[str]:
    binding: dict = {"slot": "main"} if slot else {"connection_id": "conn_1"}
    if secret_inputs is not None:
        binding["secret_inputs"] = secret_inputs
    db = SimpleNamespace(
        get_extension_connection_metadata=lambda _id: {
            "connection_id": "conn_1",
            "account_id": "account-1",
            "extension_id": "acme.provider",
            "extension_install_id": "pi_1",
            "connection_type": connection_type,
            "enabled": True,
            "runtime_status": "ready",
            "health_status": "ok",
            "run_supplied_secret_fields": run_supplied or [],
        },
        get_extension_install_contract=lambda _id: {
            "extension_id": "acme.provider",
            "install_id": "pi_1",
            "install_state": "active",
            "connection_types": CONNECTION_TYPES,
            "operation_manifest": [
                {
                    "operation_id": "send",
                    "connection_type_ids": ["provider", "provider_oauth"],
                }
            ],
        },
        get_tool=lambda _id: None,
    )
    issues = validate_extension_connector_step(
        db,
        step={
            "step_kind": "connector",
            "connector_id": "extension.acme.provider",
            "connector_install_id": "pi_1",
            "connection_binding_jsonb": binding,
            "override": {"connector": {"operation_id": "send"}},
        },
        step_path="steps[0]",
        expected_inputs=[{"name": "user_key", "type": "secret"}] if inputs is None else inputs,
    )
    return [issue["code"] for issue in issues]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, []),
        ({"secret_inputs": {"api_token": "user_key"}}, []),
        ({"secret_inputs": {"api_token": "user_key"}, "slot": True}, []),
        ({"secret_inputs": {"api_token": "user_key"}, "run_supplied": ["api_token"]}, []),
        ({"run_supplied": ["api_token"]}, ["workflow.connection_secret_input_required"]),
        (
            {"secret_inputs": {"api_tokn": "user_key"}},
            ["workflow.connection_secret_field_unknown"],
        ),
        (
            {"secret_inputs": {"api_token": "user_key"}, "connection_type": "provider_oauth"},
            ["workflow.connection_secret_inputs_unsupported"],
        ),
        (
            {"secret_inputs": {"api_token": "missing"}},
            ["workflow.connection_secret_input_missing"],
        ),
        (
            {
                "secret_inputs": {"api_token": "user_key"},
                "inputs": [{"name": "user_key", "type": "string"}],
            },
            ["workflow.connection_secret_input_missing"],
        ),
        (
            {
                "secret_inputs": {"api_token": "user_key"},
                "inputs": [
                    {
                        "name": "user_key",
                        "type": "secret",
                        "default_secret_ref": "ref",  # pragma: allowlist secret - fixture reference
                    }
                ],
                "slot": True,
            },
            ["workflow.connection_secret_input_has_default"],
        ),
        (
            {"secret_inputs": "user_key"},  # pragma: allowlist secret - invalid fixture mapping
            ["workflow.connection_secret_inputs_invalid"],
        ),
    ],
)
def test_readiness_names_a_mapping_that_cannot_work(kwargs, expected) -> None:
    assert _readiness(**kwargs) == expected


def _interface(*, required: bool, mapped: bool = True):
    binding = {"connection_id": "conn_1"} | (
        {"secret_inputs": {"api_token": "user_key"}} if mapped else {}
    )
    return interface_from_definition(
        {
            "settings": {
                "callable": {
                    "enabled": True,
                    "trigger_channels": ["api"],
                    "input_mode": "fields",
                    "expected_inputs": [
                        {"name": "user_key", "type": "secret", "required": required}
                    ],
                }
            },
            "steps": [
                {"step_id": "a", "step_kind": "connector", "connection_binding_jsonb": binding}
            ],
        }
    )


@pytest.mark.parametrize(
    ("required", "mapped", "payload", "code"),
    [
        (True, True, {}, "workflow.input.required"),
        (False, True, {}, None),
        (False, True, {"user_key": ""}, "workflow.input.secret_blank"),
        (False, True, {"user_key": "  "}, "workflow.input.secret_blank"),
        # An optional secret used in any other way keeps accepting a blank.
        (False, False, {"user_key": ""}, None),
    ],
)
def test_launch_refuses_a_blank_credential(required, mapped, payload, code) -> None:
    result = WorkflowInterfaceService().validate_inputs(
        _interface(required=required, mapped=mapped), payload
    )

    assert result.ok is (code is None)
    if code == "workflow.input.secret_blank":
        assert [error["code"] for error in result.errors] == [code]


def test_credential_inputs_are_not_part_of_the_published_contract() -> None:
    interface = _interface(required=False)

    assert interface.credential_inputs == {"user_key"}
    assert "credential_inputs" not in interface.dump()


def test_the_mapping_is_found_where_the_runtime_reads_it() -> None:
    binding = {"connection_id": "c", "secret_inputs": {"api_token": "user_key"}}

    assert connection_secret_input_names(
        [
            {"override": {"connector": {"connection_binding": binding}}},
            SimpleNamespace(connection_binding_jsonb={}, override={}),
            {
                "connection_binding_jsonb": {
                    "secret_inputs": "broken"  # pragma: allowlist secret - invalid fixture mapping
                }
            },
        ]
    ) == {"user_key"}


# --- a saved connection that expects its credential from the run ----------------


def _contract_mixin():
    from core.application.management import project_connection_contract as module
    from core.application.management.project_connection import normalize_secret_refs_payload

    mixin = next(
        value
        for value in vars(module).values()
        if isinstance(value, type) and hasattr(value, "_sanitize_public_secret_refs")
    )

    class _Service(mixin):
        _normalize_text = staticmethod(lambda value: str(value or "").strip())
        _normalize_secret_refs = staticmethod(normalize_secret_refs_payload)
        _is_internal_secret_ref_name = staticmethod(lambda name: name.startswith("_oauth_"))

    return object.__new__(_Service)


def test_a_connection_keeps_the_fields_it_expects_from_the_run() -> None:
    service = _contract_mixin()

    saved = service._sanitize_public_secret_refs({"refs": {}, "run_supplied": ["api_token"]})
    assert saved == {"run_supplied": ["api_token"]}
    # An edit that does not mention the list keeps it; an empty list clears it.
    assert service._sanitize_public_secret_refs({"refs": {}}, existing_secret_refs=saved) == saved
    assert (
        service._sanitize_public_secret_refs(
            {"refs": {}, "run_supplied": []}, existing_secret_refs=saved
        )
        == {}
    )


@pytest.mark.parametrize("value", ["api_token", [""], [1], ["_oauth_access_token"]])
def test_a_malformed_list_is_refused(value) -> None:
    with pytest.raises(ServiceValidationError):
        _contract_mixin()._sanitize_public_secret_refs({"refs": {}, "run_supplied": value})


def test_a_required_secret_counts_as_provided_only_when_declared() -> None:
    service = _contract_mixin()
    schema = {"required": ["api_token"], "properties": {"api_token": {"type": "string"}}}

    assert service._validate_secret_refs_schema(schema=schema, secret_refs=[])
    assert not service._validate_secret_refs_schema(
        schema=schema, secret_refs=[], run_supplied=("api_token",)
    )
    assert service._validate_secret_refs_schema(
        schema=schema, secret_refs=[], run_supplied=("api_token", "typo")
    )
