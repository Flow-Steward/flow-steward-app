"""Authorized file preparation, install negotiation and the provider operation wire."""

import base64

import pytest
from langchain_core.messages import HumanMessage

from core.application.extensions.extension_descriptor import validate_extension_descriptor
from core.application.orchestration.agents.agent_files import prepare_agent_files
from core.application.orchestration.extension_chat_model import (
    ExtensionChatModel,
    ExtensionLLMError,
)
from core.application.settings import llm_provider_extension_service as service
from tests.unit.test_agent_file_runtime import ArtifactPlane, context
from tests.unit.test_llm_provider_extensions import _remote_llm_a_descriptor


def _descriptor(enabled=True, platform_min="1.11.0", text_fallback=False):
    descriptor = _remote_llm_a_descriptor()
    descriptor["runtime"]["compatibility"] = {"platform_min": platform_min}
    descriptor["runtime"]["extension_contract_v2"]["llm_provider"]["file_content_blocks"] = enabled
    descriptor["runtime"]["extension_contract_v2"]["llm_provider"]["text_file_fallback"] = (
        text_fallback
    )
    return descriptor


def _model(enabled=True, text_fallback=False):
    return ExtensionChatModel(
        provider_key="llmext_fixture",
        account_id="a",
        model_id="unlisted-model",
        structured_chat_action_id="llm.chat_structured",
        file_content_blocks=enabled,
        text_file_fallback=text_fallback,
    )


@pytest.mark.parametrize("structured", [False, True])
@pytest.mark.parametrize(
    "filename,mime,raw",
    [
        ("brief.txt", "text/plain", "Содержимое файла".encode()),
        ("plain.rtf", "application/rtf", b"{\\rtf1 a document}"),
        ("order.custom", "application/vnd.widget", b"\x00\xff42"),
        ("résumé.rtf", "application/rtf", b"{\\rtf1\\bin2 \x00\xff}"),
    ],
)
def test_bound_file_reaches_extension_operation(monkeypatch, structured, filename, mime, raw):
    model = _model()
    plane = ArtifactPlane(raw, content_type=mime.upper() + "; version=2")
    plane.meta["filename"] = filename
    instructions, read_tools, blocks = prepare_agent_files(
        context(plane), model, model.provider_key
    )
    assert read_tools == []
    captured = []

    def invoke(extension, **kwargs):
        captured.append((kwargs["op_id"], kwargs["payload"]["messages"]))
        return {"status": "succeeded", "response": {"result": {"structured_output": {"ok": True}}}}

    monkeypatch.setattr(ExtensionChatModel, "_runtime_extension", lambda self: _descriptor())
    monkeypatch.setattr(service, "invoke_llm_provider_operation", invoke)
    bound = model.bind_tools([])
    if structured:
        bound = bound.with_structured_output(
            {"type": "object", "properties": {"ok": {"type": "boolean"}}}
        )
    bound.invoke([HumanMessage(content=[{"type": "text", "text": instructions}, *blocks])])
    [(operation, [message])] = captured
    assert operation == ("llm.chat_structured" if structured else "llm.chat")
    assert message["role"] == "user"
    assert message["content"][-1] == {
        "type": "file",
        "filename": filename,
        "mime_type": mime,
        "base64": base64.b64encode(raw).decode("ascii"),
    }


@pytest.mark.parametrize("resolved,current", [(False, False), (True, False)])
def test_unnegotiated_extension_rejects_file_before_dispatch(monkeypatch, resolved, current):
    model = _model(resolved)
    monkeypatch.setattr(ExtensionChatModel, "_runtime_extension", lambda self: _descriptor(current))
    monkeypatch.setattr(
        service,
        "invoke_llm_provider_operation",
        lambda *a, **kw: pytest.fail("unexpected dispatch"),
    )
    block = {"type": "file", "filename": "doc", "mime_type": "application/x-blob", "base64": "AA=="}
    with pytest.raises(ExtensionLLMError, match="file_input_unsupported"):
        model.invoke([HumanMessage(content=[block])])


@pytest.mark.parametrize(
    "name,mime,text",
    [
        ("reading.md", "text/markdown", "Содержимое"),
        ("reading.rtf", "application/rtf", "{\\rtf1 plain}"),
    ],
)
def test_file_aware_extension_keeps_bounded_text(name, mime, text):
    plane = ArtifactPlane(text.encode(), content_type=mime)
    plane.meta["filename"] = name
    model = _model(text_fallback=True)
    instructions, tools, blocks = prepare_agent_files(context(plane), model, model.provider_key)
    assert text in instructions
    assert tools == blocks == []


def test_old_extension_keeps_utf8_text_fallback_and_rejects_binary():
    model = _model(False)
    text = "Содержимое"
    plane = ArtifactPlane(text.encode("utf-8"), content_type="text/plain")
    instructions, tools, blocks = prepare_agent_files(context(plane), model, model.provider_key)
    assert text in instructions
    assert tools == blocks == []
    plane = ArtifactPlane(b"\xff", content_type="application/x-blob")
    plane.meta["filename"] = "original.blob"
    with pytest.raises(ValueError, match="file_input_unsupported"):
        prepare_agent_files(context(plane), model, model.provider_key)


@pytest.mark.parametrize("sizes", [[5 * 1024**2 + 1], [5 * 1024**2, 5 * 1024**2, 1]])
def test_extension_raw_limits_checked_before_reading(sizes):
    class Oversized:
        def list_files(self):
            return [
                {
                    "name": f"doc_{i}",
                    "filename": f"{i}.blob",
                    "content_type": "application/x-blob",
                    "size_bytes": n,
                }
                for i, n in enumerate(sizes)
            ]

        def read_bytes(self, *args, **kwargs):
            pytest.fail("file read before all metadata bounds were checked")

    model = _model()
    with pytest.raises(ValueError, match="size limit"):
        prepare_agent_files(Oversized(), model, model.provider_key)


def test_extension_file_contract_requires_host_1_11_and_literal_boolean():
    valid = validate_extension_descriptor(_descriptor())
    assert valid["valid"], valid["errors"]
    assert not validate_extension_descriptor(_descriptor(True, "1.10.0"))["valid"]
    assert not validate_extension_descriptor(_descriptor("true"))["valid"]
    assert validate_extension_descriptor(_descriptor(text_fallback=True))["valid"]
    assert not validate_extension_descriptor(_descriptor(False, text_fallback=True))["valid"]
    assert not validate_extension_descriptor(_descriptor(text_fallback="true"))["valid"]
    missing = _descriptor()
    del missing["runtime"]["compatibility"]
    assert not validate_extension_descriptor(missing)["valid"]
    assert validate_extension_descriptor(_remote_llm_a_descriptor())["valid"]


def test_failed_extension_file_operation_preserves_only_safe_category():
    failure = {
        "response": {"errors": [{"code": "file_input_unsupported", "message": "private bytes"}]}
    }
    assert service._safe_failure_category(failure) == "file_input_unsupported"


@pytest.mark.parametrize(
    "change",
    [
        {"url": "https://example.com/unsafe"},
        {"base64": "Y WJj"},
        {"base64": "YR=="},
        {"filename": "../private/document.bin"},
        {"mime_type": "application/x-private\r\nX-Other: value"},
    ],
)
def test_invalid_file_wire_content_never_reaches_extension(monkeypatch, change):
    model = _model()
    block = {
        "type": "file",
        "filename": "safe",
        "mime_type": "application/x-blob",
        "base64": "YQ==",
        **change,
    }
    monkeypatch.setattr(ExtensionChatModel, "_runtime_extension", lambda self: _descriptor())
    monkeypatch.setattr(
        service,
        "invoke_llm_provider_operation",
        lambda *a, **kw: pytest.fail("invalid content dispatched"),
    )
    with pytest.raises(ExtensionLLMError, match="file_input"):
        model.invoke([HumanMessage(content=[block])])


def test_sdk_file_rejection_does_not_persist_inline_data():
    from unittest.mock import MagicMock

    from core.application.orchestration.agents import common_runtime_helpers as helpers
    from core.application.orchestration.agents.prompt_agent_common import PromptAgent
    from core.infrastructure.db.platform_logger import PlatformLoggerCallback

    encoded = "U0VDUkVU"
    store = MagicMock()
    callback = PlatformLoggerCallback(store, project_id=1, job_id=2)

    class Rejection(ValueError):
        status_code = 415

    class Provider:
        def invoke(self, messages, **kwargs):
            error = Rejection(f"request file_data was {encoded}")
            callback.on_chain_error(error, name="structured-provider-call")
            raise error

    message = HumanMessage(
        content=[
            {
                "type": "file",
                "filename": "doc",
                "mime_type": "application/x-blob",
                "base64": encoded,
            }
        ]
    )
    with pytest.raises(Exception) as caught:
        helpers._llm_invoke_with_retry(Provider(), [message], max_retries=0)
    diagnostics = PromptAgent._extract_execution_error_metadata(caught.value)
    assert diagnostics["http_status"] == 415
    assert "file_input" in diagnostics["provider_error_code"]
    assert not diagnostics["response_excerpt"]
    assert encoded not in PromptAgent._format_execution_error(caught.value, diagnostics)
    assert "file_input_unsupported" in store.log_action.call_args.kwargs["error"]
    assert encoded not in str(store.mock_calls)


def test_changed_artifact_never_becomes_a_read_tool_or_model_block():
    from core.application.orchestration.agent_file_runtime import AgentFileAccessError

    plane = ArtifactPlane(b"original text")
    files = context(plane)
    plane.body = b"mutated bytes"
    model = _model()
    with pytest.raises(AgentFileAccessError, match="integrity"):
        prepare_agent_files(files, model, model.provider_key)


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "authentication_error", False),
        (429, "rate_limited", True),
        (503, "upstream_error", True),
    ],
)
def test_file_errors_keep_authentication_and_transient_provider_diagnostics(
    status, code, retryable
):
    from core.application.orchestration.agents.common_runtime_helpers import _llm_invoke_with_retry

    class Provider:
        def invoke(self, messages):
            error = RuntimeError("request included sensitive inline data")
            error.status_code = status
            raise error

    message = HumanMessage(
        content=[{"type": "file", "filename": "x", "mime_type": "text/plain", "base64": "YQ=="}]
    )
    with pytest.raises(RuntimeError) as caught:
        _llm_invoke_with_retry(Provider(), [message], max_retries=0)
    assert caught.value.code == code
    assert caught.value.retryable is retryable
    assert "sensitive" not in str(caught.value)
    assert caught.value.__context__ is None


def test_enabled_sources_only_expose_negotiated_flags_from_the_selected_release():
    from unittest.mock import MagicMock

    from core.application.settings.llm_provider_extension_repository import list_enabled_sources

    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [
        {"id": "capable", "descriptor_jsonb": _descriptor(text_fallback=True)},
        {"id": "legacy", "descriptor_jsonb": _remote_llm_a_descriptor()},
        {"id": "incompatible", "descriptor_jsonb": _descriptor(platform_min="1.10.0")},
    ]
    rows = list_enabled_sources(conn, account_id="a")
    assert [(r["id"], r["file_content_blocks"], r["text_file_fallback"]) for r in rows] == [
        ("capable", True, True),
        ("legacy", False, False),
        ("incompatible", False, False),
    ]
    assert all("descriptor_jsonb" not in r for r in rows)
    query, params = cursor.execute.call_args.args
    assert "release.release_id = ei.release_id" in query
    assert params == ("a",)


@pytest.mark.parametrize(
    "release,enabled", [("replaced", True), ("original", False), ("original", True)]
)
def test_subprocess_cannot_send_file_after_resolved_release_changes(monkeypatch, release, enabled):
    from core.infrastructure.extension_runtime import extension_runtime_entrypoints as operations
    from core.infrastructure.extension_runtime import extension_runtime_helpers as runtime

    snapshot = _descriptor()
    extension = {
        "install_id": "selected",
        "release_id": "original",
        "manifest": snapshot,
        "runtime_mode": "subprocess",
    }
    current = {"install_id": "selected", "release_id": release, "manifest": _descriptor(enabled)}
    monkeypatch.setattr(
        runtime,
        "resolve_extension_runtime_record_by_install_id",
        lambda *args, **kwargs: (current, None),
    )
    captured = []

    def invoke(record, **kwargs):
        captured.append((record, kwargs["input_payload"]["messages"][0]["content"][0]))
        return {"status": "succeeded", "response": {"result": {"ok": True}}}

    monkeypatch.setattr(operations, "run_extension_action", invoke)
    block = {"type": "file", "filename": "example", "mime_type": "text/plain", "base64": "YQ=="}
    result = service.invoke_llm_provider_operation(
        extension,
        op_kind="action",
        op_id="llm.chat",
        payload={"messages": [{"role": "user", "content": [block]}]},
        account_id="a",
    )
    if release == "original" and enabled:
        assert result["status"] == "succeeded"
        assert captured == [(current, block)]
    else:
        assert result == {"status": "failed", "detail": "model_unavailable", "response": {}}
        assert captured == []


@pytest.mark.parametrize("paged", [False, True], ids=["inline", "read-tool"])
def test_text_fallback_provider_error_keeps_file_bytes_out_of_diagnostics(monkeypatch, paged):
    from unittest.mock import MagicMock

    from langchain_core.messages import AIMessage

    from core.application.orchestration.agents import common
    from core.application.orchestration.agents.prompt_agent_common import PromptAgent
    from core.infrastructure.config.runtime_env import runtime_env
    from core.infrastructure.db.platform_logger import PlatformLoggerCallback

    canary = "confidential-brief-2841"
    store = MagicMock()
    callback = PlatformLoggerCallback(store, project_id=1, job_id=2)

    class Model:
        provider_key = "llmext_text"

        def bind_tools(self, tools):
            return self

        def with_structured_output(self, schema, **kwargs):
            return self

        def invoke(self, messages, **kwargs):
            if paged and not any(message.type == "tool" for message in messages):
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "read", "name": "read_agent_file", "args": {"name": "document"}}
                    ],
                )
            assert any(
                canary in message.content
                for message in messages
                if isinstance(message.content, str)
            )
            error = RuntimeError(f"upstream echoed the document: {canary}")
            callback.on_chain_error(error, name="nested-provider")
            raise error

    monkeypatch.setitem(runtime_env, "FS_AGENT_FILE_INLINE_MAX_CHARS", "0" if paged else "1000")
    monkeypatch.setattr(common, "get_chat_model", lambda *a, **kw: Model())
    monkeypatch.setattr(common, "build_context_block", lambda *a, **kw: "")
    monkeypatch.setattr(common, "emit_event", lambda *a, **kw: None)
    with pytest.raises(RuntimeError) as caught:
        common.invoke_agent(
            state={"project_config": {}},
            persona={"system_prompt": "read"},
            platform_config={},
            task_input="Read it",
            agent_name="fixture",
            file_context=context(ArtifactPlane(canary.encode())),
            final_response_schema={"type": "object"} if not paged else None,
        )
    diagnostics = PromptAgent._extract_execution_error_metadata(caught.value)
    assert canary not in PromptAgent._format_execution_error(caught.value, diagnostics)
    assert canary not in str(store.mock_calls)
    assert "upstream_error" in store.log_action.call_args.kwargs["error"]


def test_unreadable_paged_file_is_rejected_before_tool_or_model_call(monkeypatch):
    from core.infrastructure.config.runtime_env import runtime_env

    monkeypatch.setitem(runtime_env, "FS_AGENT_FILE_INLINE_MAX_CHARS", "0")
    plane = ArtifactPlane(b"header" + b"\xff", content_type="text/plain")
    plane.meta["filename"] = "notes.txt"
    legacy = _model(False)
    with pytest.raises(ValueError, match="file_input_unsupported"):
        prepare_agent_files(context(plane), legacy, legacy.provider_key)


def test_successful_openai_request_keeps_authorized_file_out_of_sdk_debug_log(caplog):
    import logging

    import httpx
    from langchain_openai import ChatOpenAI
    from pydantic import SecretStr

    from core.application.orchestration.agents.common_runtime_helpers import _llm_invoke_with_retry

    raw = b"%PDF-1.4\nfile-private-024689ab"
    data = base64.b64encode(raw).decode("ascii")
    received = []

    def reply(request):
        received.append(request.content)
        return httpx.Response(
            200,
            json={
                "id": "mock-response",
                "model": "offline",
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(reply)) as http_client:
        model = ChatOpenAI(
            model="offline",
            api_key=SecretStr("fixture"),
            base_url="https://api.openai.com/v1",
            http_client=http_client,
            use_responses_api=False,
            max_retries=0,
        )
        plane = ArtifactPlane(raw, content_type="application/pdf")
        plane.meta["filename"] = "brief.pdf"
        _, _, blocks = prepare_agent_files(context(plane), model, "openai")
        with caplog.at_level(logging.DEBUG, logger="openai._base_client"):
            response = _llm_invoke_with_retry(model, [HumanMessage(content=blocks)], max_retries=0)
            logging.getLogger("openai._base_client").debug("ordinary SDK diagnostic")
    assert response.content == "ok"
    assert data.encode() in received[0]
    assert "ordinary SDK diagnostic" in caplog.text
    assert data not in caplog.text


def test_large_utf8_file_still_pages_on_legacy_text_transport(monkeypatch):
    from core.infrastructure.config.runtime_env import runtime_env

    monkeypatch.setitem(runtime_env, "FS_AGENT_FILE_INLINE_MAX_CHARS", "0")
    raw = b"a" * (5 * 1024**2) + b"final page"
    plane = ArtifactPlane(raw, content_type="text/plain")
    plane.meta["filename"] = "long.txt"
    legacy = _model(False)
    instructions, tools, blocks = prepare_agent_files(context(plane), legacy, legacy.provider_key)
    assert blocks == []
    assert "final page" not in instructions
    assert tools[0].invoke({"name": "document", "offset": len(raw) - 10}).endswith("final page")
