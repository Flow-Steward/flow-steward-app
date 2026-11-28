"""Exercise both wire actions of the installed File Witness acceptance fixture.

Run in the isolated, seeded application's runtime. This operator probe uses the
real model resolver, artifact authorization, serializers and extension dispatcher.
It does not submit a workflow or call an external LLM provider.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from secrets import token_hex
from tempfile import TemporaryDirectory

from langchain_core.messages import HumanMessage

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import LocalFilesystemStorageAdapter
from core.application.orchestration.agent_file_runtime import AgentFileRuntime
from core.application.orchestration.agents.agent_files import prepare_agent_files
from core.application.orchestration.model_provider import get_chat_model
from core.application.settings import llm_provider_extension_repository as repository
from core.infrastructure.db.platform_stores import PlatformConnectionStore

RECEIPT_SCHEMA = {
    "type": "object",
    "required": ["model", "files"],
    "properties": {"model": {"type": "string"}, "files": {"type": "array"}},
    "additionalProperties": False,
}


def probe(account_id: str, project_id: str) -> list[dict]:
    sources = repository.list_enabled_sources(
        PlatformConnectionStore.get_shared_instance().conn, account_id=account_id
    )
    (provider,) = [
        s["provider_key"] for s in sources if s["extension_id"] == "fixture.file-witness"
    ]
    results = []
    with TemporaryDirectory() as directory:
        plane = ArtifactDatasetPlane(storage=LocalFilesystemStorageAdapter(root_dir=directory))
        for model_id in ("witness-slate", "witness-copper"):
            model = get_chat_model(
                {
                    "account_id": account_id,
                    "agents_config": {"default_provider": provider, "default_model": model_id},
                }
            )
            for mode in ("chat", "structured_chat"):
                # The marker never appears in the filename, prompt, schema or other metadata.
                marker = token_hex(12)
                if mode == "structured_chat":
                    filename, mime = "wire-sample.rtf", "application/rtf"
                    raw = b"{\\rtf1\\ansi FS-WITNESS=" + marker.encode("ascii") + b"}\n"
                else:
                    filename, mime = "wire-sample.witness", "application/x-witness-wire"
                    raw = b"\xff\x80\0FS-WITNESS=" + marker.encode("ascii") + b"\0"
                scope = {
                    "account_id": account_id,
                    "project_id": project_id,
                    "job_id": token_hex(12),
                }
                handle, _ = plane.create_artifact(
                    owner_scope=scope,
                    run_id=scope["job_id"],
                    step_id="producer",
                    filename=filename,
                    content_type=mime,
                    body=raw,
                )
                files = AgentFileRuntime(plane=plane, **scope).bind_files(
                    [{"name": "sample", "source": "state.inputs.sample"}],
                    {"inputs": {"sample": f"artifact:{handle.artifact_id}"}},
                )
                prompt, _, blocks = prepare_agent_files(files, model, provider)
                messages = [HumanMessage(content=[{"type": "text", "text": prompt}, *blocks])]
                if mode == "chat":
                    received = json.loads(model.invoke(messages).content)
                else:
                    received = model.with_structured_output(RECEIPT_SCHEMA).invoke(messages)
                expected = {
                    "model": model_id,
                    "files": [
                        {
                            "filename": filename,
                            "mime_type": mime,
                            "size": len(raw),
                            "sha256": hashlib.sha256(raw).hexdigest(),
                            "code": marker,
                        }
                    ],
                }
                if received != expected:
                    raise AssertionError(f"{model_id} {mode} returned a different byte receipt")
                results.append({"action": mode, **received})
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--project-id", required=True)
    args = parser.parse_args()
    print(json.dumps(probe(args.account_id, args.project_id), indent=2))
