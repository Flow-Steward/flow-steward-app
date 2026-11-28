"""Synthetic LLM provider for verifying the host's actual subprocess file wire."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sys

MODELS = ("witness-slate", "witness-copper")


def file_receipts(messages: list[dict]) -> list[dict]:
    receipts = []
    for message in messages:
        content = message["content"]
        if message["role"] != "user" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "file":
                continue
            raw = base64.b64decode(block["base64"], validate=True)
            marker = re.search(rb"FS-WITNESS=([a-zA-Z0-9_-]{1,80})(?![a-zA-Z0-9_-])", raw)
            receipts.append(
                {
                    "filename": block["filename"],
                    "mime_type": block["mime_type"],
                    "size": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "code": marker[1].decode("ascii") if marker else "",
                }
            )
    return receipts


def chat(payload: dict, *, structured: bool) -> dict:
    model = payload["model_id"]
    if model not in MODELS:
        raise ValueError("model_unavailable")
    messages = payload["messages"]
    last = messages[-1]
    title = payload.get("schema", {}).get("title")
    receipts = file_receipts(messages)
    result = {"model": model, "files": receipts}
    if title == "PhaseResultV2":
        receipt_json = json.dumps(result, sort_keys=True)
        result = {
            "schema_version": "phase_result_v2",
            "status": "pass" if receipts else "fail",
            "summary": receipt_json,
            "artifacts": {"receipt": receipt_json},
            "evidence": [item["sha256"] for item in receipts],
            "errors": [] if receipts else ["No file blocks were received."],
            "files_to_touch": [],
            "next_action": "next_phase",
            "confidence": 1.0,
        }
        text = json.dumps(result)
    elif receipts:
        text = json.dumps(result, sort_keys=True)
    elif title == "flow_steward_structured_probe":
        result = {"status": "ok", "items": [{"id": 7, "label": "verified"}]}
        text = json.dumps(result)
    elif last["role"] == "tool" and last.get("name") == "flow_steward_capability_probe":
        text = json.loads(last["content"])["value"]
        result = {"status": "ok", "tool_value": text}
    elif any(
        tool["function"]["name"] == "flow_steward_capability_probe"
        for tool in payload.get("tools", [])
    ):
        return {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "witness-probe",
                        "name": "flow_steward_capability_probe",
                        "arguments": {"key": "probe"},
                    }
                ],
            },
            "finish_reason": "tool_calls",
        }
    elif last["content"] == "Return exactly basic-ok.":
        text = "basic-ok"
    else:
        text = json.dumps(result, sort_keys=True)
    response = {"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}
    if structured:
        response["structured_output"] = result
    return response


def dispatch(request: dict) -> dict:
    if request["mode"] == "query" and request["query"]["query_id"] == "llm.list_models":
        query = request["query"].get("params", {})
        start = int(query.get("cursor") or 0)
        stop = start + max(1, int(query.get("limit") or 100))
        return {
            "models": [
                {
                    "model_id": model,
                    "label": model,
                    "capabilities": ["chat", "tools", "structured_output"],
                }
                for model in MODELS[start:stop]
            ],
            "next_cursor": str(stop) if stop < len(MODELS) else "",
            "snapshot_complete": True,
        }
    if request["mode"] == "action":
        action = request["action"]
        if action["action_id"] in {"llm.chat", "llm.chat_structured"}:
            return chat(action["input"], structured=action["action_id"] == "llm.chat_structured")
    raise ValueError("unknown_operation")


if __name__ == "__main__":
    try:
        output = {"ok": True, "result": dispatch(json.load(sys.stdin)), "errors": []}
    except (ValueError, TypeError, KeyError, IndexError):
        print(
            json.dumps(
                {"ok": False, "error_code": "invalid_response", "error": "Invalid fixture request"}
            )
        )
        sys.exit(2)
    print(json.dumps(output))
