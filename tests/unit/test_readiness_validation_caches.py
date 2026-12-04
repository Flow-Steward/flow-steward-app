from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from core.application.registry import output_contract_fields
from core.application.registry.io_resolver import IOResolver
from core.infrastructure.db.platform_logger_core_mixin import PlatformLoggerCoreMixin


def test_schema_check_runs_once_per_schema_text(monkeypatch: pytest.MonkeyPatch) -> None:
    output_contract_fields._check_schema_text.cache_clear()
    checked: list[dict] = []
    original = Draft202012Validator.check_schema

    def _count(schema):
        checked.append(schema)
        return original(schema)

    monkeypatch.setattr(Draft202012Validator, "check_schema", staticmethod(_count))
    row = {"name": "total", "type": "number", "description": "Order total"}
    first = output_contract_fields._declaration_views(row, None)
    second = output_contract_fields._declaration_views(dict(row), None)

    assert first == second
    # One declaration view and one response view, each checked once.
    assert len(checked) == 2


def test_invalid_schema_fails_on_every_declaration() -> None:
    output_contract_fields._check_schema_text.cache_clear()
    row = {"name": "broken", "type": "json"}
    for _ in range(2):
        with pytest.raises(SchemaError):
            output_contract_fields._declaration_views(row, {"type": 12})


class _CountingResolver(IOResolver):
    def __init__(self, *, keep: bool) -> None:
        super().__init__(object(), keep_definition_graphs=keep)
        self.collected: list[str] = []

    def _collect_step_outputs_uncached(self, step, **_options):
        self.collected.append(step["step_id"])
        return [{"name": "out", "step_id": step["step_id"], "description_params": {}}]


def test_readiness_resolver_collects_each_step_once_and_hands_out_copies() -> None:
    resolver = _CountingResolver(keep=True)
    step = {"step_id": "fetch"}

    first = resolver._collect_step_outputs(step, include_runtime_io=False)
    first[0]["description_params"]["mutated"] = True
    second = resolver._collect_step_outputs(step, include_runtime_io=False)
    resolver._collect_step_outputs(step, include_runtime_io=True)

    assert resolver.collected == ["fetch", "fetch"]  # one per distinct option set
    assert second == [{"name": "out", "step_id": "fetch", "description_params": {}}]


def test_default_resolver_does_not_keep_step_outputs() -> None:
    resolver = _CountingResolver(keep=False)
    step = {"step_id": "fetch"}

    resolver._collect_step_outputs(step)
    resolver._collect_step_outputs(step)

    assert resolver.collected == ["fetch", "fetch"]


class _StoreStub(PlatformLoggerCoreMixin):
    def __init__(self, dsn: str, *, schema_ok: bool = True) -> None:
        self.dsn = dsn
        self.schema_ok = schema_ok
        self.calls: list[str] = []

    def _backfill_plaintext_secret_storage(self) -> None:
        self.calls.append("secrets")

    def _backfill_plaintext_attachment_storage(self) -> None:
        self.calls.append("attachments")

    def _validate_attachment_encryption_schema(self) -> None:
        self.calls.append("validate")
        if not self.schema_ok:
            raise RuntimeError("Attachment encryption schema is incomplete")


def test_storage_preparation_runs_once_per_database() -> None:
    dsn = "postgresql://storage-once.test/a"
    PlatformLoggerCoreMixin._storage_ready_dsns.discard(dsn)
    first, second = _StoreStub(dsn), _StoreStub(dsn)

    first._prepare_storage_once()
    second._prepare_storage_once()

    assert first.calls == ["secrets", "attachments", "validate"]
    assert second.calls == []
    PlatformLoggerCoreMixin._storage_ready_dsns.discard(dsn)


def test_incomplete_attachment_schema_is_checked_again() -> None:
    dsn = "postgresql://storage-once.test/b"
    PlatformLoggerCoreMixin._storage_ready_dsns.discard(dsn)
    broken = _StoreStub(dsn, schema_ok=False)

    for _ in range(2):
        with pytest.raises(RuntimeError, match="incomplete"):
            broken._prepare_storage_once()

    assert broken.calls.count("validate") == 2
    assert dsn not in PlatformLoggerCoreMixin._storage_ready_dsns


def test_extension_manifest_is_parsed_once_per_content(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    from core.infrastructure.extension_runtime import extension_runtime_manifest as manifest

    manifest._parse_yaml_text.cache_clear()
    parsed: list[str] = []
    original = yaml.safe_load

    def _count(text):
        parsed.append(text)
        return original(text)

    monkeypatch.setattr(yaml, "safe_load", _count)
    path = tmp_path / "extension.yaml"
    path.write_text("id: demo\nactions:\n  - name: one\n", encoding="utf-8")

    first = manifest._load_manifest_file(path)
    first["actions"].append({"name": "added by a caller"})
    second = manifest._load_manifest_file(path)

    assert len(parsed) == 1
    assert second == {"id": "demo", "actions": [{"name": "one"}]}

    path.write_text("id: demo\nactions: []\n", encoding="utf-8")
    assert manifest._load_manifest_file(path) == {"id": "demo", "actions": []}
    assert len(parsed) == 2  # an edited manifest is parsed again
