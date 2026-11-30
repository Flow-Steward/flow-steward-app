"""Capture the pinned adapters' outbound requests without contacting a provider."""

import asyncio
import base64
import json

import httpx
import pytest
from langchain_core.messages import HumanMessage

from core.application.orchestration.agents.agent_files import prepare_agent_files

_CREDENTIAL = "fixture"
_PDF = b"%PDF-1.7\nfile-input-proof\n%%EOF"
_PDF_B64 = base64.b64encode(_PDF).decode()
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
)


class AttachmentContext:
    def __init__(self, attachments, *, text_readable=False):
        self.attachments = attachments
        self.text_readable = text_readable

    def list_files(self):
        return [
            {
                "name": f"item_{i}",
                "filename": filename,
                "content_type": mime,
                "size_bytes": len(body),
                "text_readable": self.text_readable and mime.startswith("text/"),
            }
            for i, (filename, mime, body) in enumerate(self.attachments)
        ]

    def read_bytes(self, name, *, max_size_bytes):
        body = self.attachments[int(name.split("_")[1])][2]
        assert len(body) <= max_size_bytes
        return body

    def read_text(self, name, offset, max_chars):
        text = self.attachments[int(name.split("_")[1])][2].decode("utf-8")
        page = text[offset : offset + max_chars]
        next_offset = offset + len(page)
        return {"text": page, "next_offset": next_offset, "eof": next_offset == len(text)}


def _message(model, provider, *attachments, text_readable=False):
    context = AttachmentContext(attachments, text_readable=text_readable)
    instructions, _, blocks = prepare_agent_files(context, model, provider)
    return HumanMessage(
        content=[
            {"type": "text", "text": "Read my attachments"},
            {"type": "text", "text": instructions},
            *blocks,
        ]
    )


def _record(requests):
    def handler(request):
        requests.append((request.url.path, json.loads(request.content)))
        return httpx.Response(400, json={"error": {"code": 400, "message": "captured request"}})

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("responses", [False, True], ids=["chat", "responses"])
def test_openai_sends_pdf_and_image_without_sdk_profile(responses):
    from langchain_openai import ChatOpenAI
    from openai import BadRequestError

    requests = []
    with httpx.Client(transport=_record(requests)) as client:
        model = ChatOpenAI(
            model="unlisted-model",
            api_key=_CREDENTIAL,
            base_url="https://api.openai.com/v1",
            http_client=client,
            use_responses_api=responses,
            max_retries=0,
        )
        message = _message(
            model, "openai", ("brief.pdf", "application/pdf", _PDF), ("icon.png", "image/png", _PNG)
        )
        with pytest.raises(BadRequestError, match="captured request"):
            model.invoke([message])

    [(path, payload)] = requests
    image_url = "data:image/png;base64," + base64.b64encode(_PNG).decode()
    file_data = "data:application/pdf;base64," + _PDF_B64
    if responses:
        assert path == "/v1/responses"
        content = payload["input"][0]["content"]
        assert {"type": "input_file", "filename": "brief.pdf", "file_data": file_data} in content
        assert any(b.get("type") == "input_image" and b["image_url"] == image_url for b in content)
    else:
        assert path == "/v1/chat/completions"
        content = payload["messages"][0]["content"]
        assert {
            "type": "file",
            "file": {"filename": "brief.pdf", "file_data": file_data},
        } in content
        assert any(
            b.get("type") == "image_url" and b["image_url"]["url"] == image_url for b in content
        )
    assert content[0]["text"] == "Read my attachments"


def test_openai_chat_sends_wav_and_mp3_formats():
    from langchain_openai import ChatOpenAI
    from openai import BadRequestError

    requests = []
    with httpx.Client(transport=_record(requests)) as client:
        model = ChatOpenAI(
            model="unlisted-audio-model",
            api_key=_CREDENTIAL,
            base_url="https://api.openai.com/v1",
            http_client=client,
            use_responses_api=False,
            max_retries=0,
        )
        message = _message(
            model, "openai", ("a.wav", "audio/wav", b"WAV"), ("b.mp3", "audio/mpeg", b"MP3")
        )
        with pytest.raises(BadRequestError, match="captured request"):
            model.invoke([message])

    [(path, payload)] = requests
    assert path == "/v1/chat/completions"
    assert [
        b["input_audio"] for b in payload["messages"][0]["content"] if b["type"] == "input_audio"
    ] == [{"data": "V0FW", "format": "wav"}, {"data": "TVAz", "format": "mp3"}]


def test_openai_responses_sends_non_pdf_document():
    from langchain_openai import ChatOpenAI
    from openai import BadRequestError

    mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    requests = []
    with httpx.Client(transport=_record(requests)) as client:
        model = ChatOpenAI(
            model="unlisted-model",
            api_key=_CREDENTIAL,
            base_url="https://api.openai.com/v1",
            http_client=client,
            use_responses_api=True,
            max_retries=0,
        )
        message = _message(model, "openai", ("notes.docx", mime, b"PK\x03\x04"))
        with pytest.raises(BadRequestError, match="captured request"):
            model.invoke([message])

    [(path, payload)] = requests
    assert path == "/v1/responses"
    assert {
        "type": "input_file",
        "filename": "notes.docx",
        "file_data": f"data:{mime};base64,UEsDBA==",
    } in payload["input"][0]["content"]


@pytest.mark.parametrize(
    ("responses", "filename", "mime"),
    [
        (True, "recording.wav", "audio/wav"),
        (
            False,
            "report.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
    ],
    ids=["responses-audio", "chat-non-pdf"],
)
def test_openai_rejects_unrepresentable_files_before_reading(responses, filename, mime):
    from langchain_openai import ChatOpenAI

    class UnreadContext(AttachmentContext):
        def read_bytes(self, name, *, max_size_bytes):
            pytest.fail("Unrepresentable file was read")

    model = ChatOpenAI(model="unlisted-model", api_key=_CREDENTIAL, use_responses_api=responses)
    context = UnreadContext([(filename, mime, b"unread")])
    with pytest.raises(ValueError, match="file_input_unsupported"):
        prepare_agent_files(context, model, "openai")


def test_anthropic_sends_document_title_and_image_without_sdk_profile(monkeypatch):
    from anthropic import BadRequestError
    from langchain_anthropic import ChatAnthropic, chat_models

    requests = []
    with httpx.Client(transport=_record(requests)) as client:
        monkeypatch.setattr(chat_models, "_get_default_httpx_client", lambda **_kwargs: client)
        model = ChatAnthropic(model="unlisted-model", api_key=_CREDENTIAL, max_retries=0)
        message = _message(
            model,
            "anthropic",
            ("brief.pdf", "application/pdf", _PDF),
            ("icon.png", "image/png", _PNG),
            ("notes.txt", "text/plain", b"Anthropic bounded text"),
            text_readable=True,
        )
        with pytest.raises(BadRequestError, match="captured request"):
            model.invoke([message])

    [(path, payload)] = requests
    assert path == "/v1/messages"
    content = payload["messages"][0]["content"]
    assert content[0]["text"] == "Read my attachments"
    assert any("Anthropic bounded text" in part.get("text", "") for part in content)
    assert {
        "type": "document",
        "title": "brief.pdf",
        "source": {"type": "base64", "media_type": "application/pdf", "data": _PDF_B64},
    } in content
    assert {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.b64encode(_PNG).decode(),
        },
    } in content


def test_google_sends_files_and_media_as_inline_data():
    from langchain_google_genai import ChatGoogleGenerativeAI

    from core.application.orchestration.model_provider import _build_pinned_google_chat_model

    requests = []

    def respond(request):
        requests.append((request.url.path, json.loads(request.content)))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "ok"}]},
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    attachments = [
        ("brief.pdf", "application/pdf", _PDF),
        ("icon.png", "image/png", _PNG),
        ("recording.wav", "audio/wav", b"WAV"),
        ("clip.mp4", "video/mp4", b"clip"),
        ("experiment.source", "application/x-experiment", b"unlisted MIME payload"),
        ("notes.txt", "text/plain", "Google UTF-8 ü\r\n".encode()),
    ]
    model = _build_pinned_google_chat_model(
        ChatGoogleGenerativeAI,
        model="unlisted-gemini-model",
        google_api_key=_CREDENTIAL,
        client_args={"transport": httpx.MockTransport(respond)},
    )
    try:
        assert (
            model.invoke([_message(model, "google", *attachments, text_readable=True)]).content
            == "ok"
        )
    finally:
        model.client.close()
        asyncio.run(model.async_client.aclose())
    [(path, payload)] = requests
    assert path.endswith("/models/unlisted-gemini-model:generateContent")
    parts = payload["contents"][0]["parts"]
    assert parts[0]["text"] == "Read my attachments"
    # google-genai serializes bytes with the URL-safe base64 alphabet.
    inline = [part["inlineData"] for part in parts if "inlineData" in part]
    assert [
        (blob["mimeType"], base64.b64decode(blob["data"], altchars=b"-_", validate=True))
        for blob in inline
    ] == [(mime, body) for _, mime, body in attachments]


@pytest.mark.parametrize("provider", ["openai_compatible", "azure_openai"])
def test_named_chat_endpoint_sends_image_in_native_shape(provider):
    from langchain_openai import AzureChatOpenAI, ChatOpenAI
    from openai import BadRequestError

    requests = []
    with httpx.Client(transport=_record(requests)) as client:
        kwargs = {
            "model": "unlisted-deployment",
            "api_key": _CREDENTIAL,
            "http_client": client,
            "metadata": {"flow_steward_provider_policy": provider},
            "max_retries": 0,
        }
        if provider == "azure_openai":
            model = AzureChatOpenAI(
                azure_endpoint="https://fixture.invalid",
                azure_deployment="unlisted-deployment",
                api_version="2025-01-01-preview",
                **kwargs,
            )
        else:
            model = ChatOpenAI(base_url="https://fixture.invalid/v1", **kwargs)
        with pytest.raises(BadRequestError, match="captured request"):
            model.invoke([_message(model, provider, ("icon.png", "image/png", _PNG))])

    [(path, payload)] = requests
    assert path.endswith("/chat/completions")
    assert {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64," + base64.b64encode(_PNG).decode()},
    } in payload["messages"][0]["content"]


def test_compatible_url_does_not_inherit_official_openai_document_support():
    from langchain_openai import ChatOpenAI

    model = ChatOpenAI(
        model="unlisted-model", api_key=_CREDENTIAL, base_url="https://fixture.invalid/v1"
    )
    with pytest.raises(ValueError, match="file_input_unsupported"):
        _message(model, "openai", ("brief.pdf", "application/pdf", _PDF))


@pytest.mark.parametrize("responses", [False, True], ids=["chat-text", "responses-original-file"])
def test_openai_uses_original_utf8_file_on_document_endpoint(responses):
    from langchain_openai import ChatOpenAI
    from openai import BadRequestError

    text = "Résumé: Ж\r\n"
    requests = []
    with httpx.Client(transport=_record(requests)) as client:
        model = ChatOpenAI(
            model="unlisted-model",
            api_key=_CREDENTIAL,
            http_client=client,
            base_url="https://api.openai.com/v1",
            use_responses_api=responses,
            max_retries=0,
        )
        message = _message(
            model, "openai", ("notes.txt", "text/plain", text.encode()), text_readable=True
        )
        with pytest.raises(BadRequestError, match="captured request"):
            model.invoke([message])
    [(path, payload)] = requests
    if responses:
        assert path == "/v1/responses"
        content = payload["input"][0]["content"]
        assert {
            "type": "input_file",
            "filename": "notes.txt",
            "file_data": "data:text/plain;base64," + base64.b64encode(text.encode()).decode(),
        } in content
        assert all(text not in part.get("text", "") for part in content)
    else:
        assert path == "/v1/chat/completions"
        content = payload["messages"][0]["content"]
        assert any(text in part["text"] for part in content if part["type"] == "text")
        assert all(part["type"] == "text" for part in content)
