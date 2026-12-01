"""Retention policy ownership at the Settings and scheduled-cleanup boundary."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.settings.platform_contracts import CoreEntitlementService
from core.application.tooling.ops import retention_cleanup
from core.entrypoints.admin import settings_retention

OPERATOR = "test_operator"
EFFECTIVE = {
    "action_logs_days": 7,
    "job_logs_days": 8,
    "trash_days": 9,
    "terminal_job_checkpoints_days": 30,
    "revisions_keep": 5,
}


class _Source:
    def __init__(self, limits):
        self.limits = limits

    def features_for(self, account_id):
        return ()

    def limits_for(self, account_id):
        if account_id == "unavailable" or self.limits is None:
            raise RuntimeError("source unavailable")
        return self.limits


class _DelegatedSource(_Source):
    def __init__(self, owner=None, *, storage_limits=None):
        super().__init__(storage_limits)
        self.owner = owner

    def retention_policy_owner(self, account_id, default_account_id):
        return self.owner or default_account_id


def _service(limits=None, owner=OPERATOR, *, source=None):
    service = CoreEntitlementService()
    with service.platform_module_scope(owner, ("entitlement_source",)):
        service.register_entitlement_source(source or _Source(limits))
    return service


def _client(service, calls, *, account_id="tenant", scoped_account_id=None):
    def read_settings(*, defaults, account_id):
        if account_id == DEFAULT_ACCOUNT_ID:
            return {**EFFECTIVE, "approval_journal_retention_days": 120}
        assert account_id == "tenant"
        return {**defaults, "action_logs_days": 90, "approval_journal_retention_days": 0}

    def save_settings(body, *, actor, account_id):
        assert actor == "admin"
        calls.append(body)
        return {**body, "account_id": account_id}

    app = FastAPI()
    app.include_router(
        settings_retention.create_settings_retention_router(
            require_authenticated_user=lambda *_args, **_kwargs: {
                "account_id": account_id,
                "roles": ["admin"],
            },
            auth_admin_roles={"admin"},
            get_logger_only=lambda: SimpleNamespace(
                get_retention_settings=read_settings, save_retention_settings=save_settings
            ),
            request_scope=lambda _request: SimpleNamespace(
                account_id=scoped_account_id or account_id
            ),
            resolve_actor_username=lambda *_args, **_kwargs: "admin",
            entitlement_service=lambda: service,
        )
    )
    return TestClient(app)


def test_operator_values_replace_local_settings_and_cannot_be_saved_by_tenant(monkeypatch):
    monkeypatch.setattr(
        settings_retention, "_runtime_env", {"FS_REQUIRED_ENTITLEMENT_SOURCE": OPERATOR}
    )
    calls = []
    client = _client(
        _service({f"retention_{key}": value for key, value in EFFECTIVE.items()}), calls
    )

    fetched = client.get("/api/settings/retention")
    assert fetched.status_code == 200
    assert fetched.json()["managed"] is True
    assert fetched.json()["settings"] == EFFECTIVE

    response = client.post("/api/settings/retention", json={"action_logs_days": 60})
    assert response.status_code == 403
    assert not calls


@pytest.mark.parametrize(
    "service",
    [
        None,
        _service({f"retention_{key}": value for key, value in EFFECTIVE.items()}, owner="wrong"),
        _service(None),
        _service({}),
        _service({"retention_action_logs_days": 7}),
        _service(
            {
                **{f"retention_{key}": value for key, value in EFFECTIVE.items()},
                "retention_trash_days": 0,
            }
        ),
    ],
)
def test_unavailable_required_source_hides_local_values_and_blocks_saving(monkeypatch, service):
    monkeypatch.setattr(
        settings_retention, "_runtime_env", {"FS_REQUIRED_ENTITLEMENT_SOURCE": OPERATOR}
    )
    calls = []
    client = _client(service, calls)

    fetched = client.get("/api/settings/retention")
    assert fetched.status_code == 503
    assert fetched.json()["available"] is False
    assert fetched.json()["managed"] is True
    assert fetched.json()["settings"] == {}
    assert client.post("/api/settings/retention", json={"action_logs_days": 60}).status_code == 503
    assert not calls


def test_oss_admin_can_still_edit_local_retention(monkeypatch):
    monkeypatch.setattr(settings_retention, "_runtime_env", {})
    calls = []
    client = _client(None, calls)

    fetched = client.get("/api/settings/retention")
    assert fetched.status_code == 200
    assert fetched.json()["managed"] is False
    assert fetched.json()["settings"]["action_logs_days"] == 90
    assert client.post("/api/settings/retention", json={"action_logs_days": 60}).status_code == 200
    assert calls == [{"action_logs_days": 60}]


def test_optional_source_without_retention_keeps_local_settings(monkeypatch):
    monkeypatch.setattr(settings_retention, "_runtime_env", {})
    calls = []
    client = _client(_service({"concurrent_runs": 2}), calls)

    assert client.get("/api/settings/retention").json()["managed"] is False
    assert client.post("/api/settings/retention", json={"action_logs_days": 60}).status_code == 200
    assert calls == [{"action_logs_days": 60}]


def test_scheduled_retention_uses_operator_values_and_excludes_unavailable_account(monkeypatch):
    monkeypatch.setattr(
        retention_cleanup, "_runtime_env", {"FS_REQUIRED_ENTITLEMENT_SOURCE": OPERATOR}
    )
    monkeypatch.setattr(retention_cleanup, "resolve_observability_dsn", lambda _dsn: "unused")
    monkeypatch.setattr(retention_cleanup, "_table_exists", lambda *_args: False)
    monkeypatch.setattr(
        retention_cleanup, "_list_account_ids", lambda *_args, **_kwargs: ["unavailable", "tenant"]
    )
    monkeypatch.setattr(
        retention_cleanup.system_settings_store,
        "get_retention_settings",
        lambda **_kwargs: {**dict.fromkeys(EFFECTIVE, 1), "approval_journal_retention_days": 90},
    )
    cfg = retention_cleanup.RetentionConfig(
        jobs_days=30,
        job_logs_days=30,
        action_logs_days=30,
        events_days=30,
        retry_queue_days=14,
        trash_days=30,
        terminal_job_checkpoints_days=30,
        dry_run=False,
        retention_defaults=dict(EFFECTIVE),
        action_logs_days_override=2,
    )
    monkeypatch.setattr(retention_cleanup, "resolve_retention_config", lambda *_args: cfg)

    def cleanup(_dsn, resolved_config):
        conn = SimpleNamespace(cursor=lambda: nullcontext())
        policies = retention_cleanup._resolve_account_retention_policies(
            conn, cfg=resolved_config, cache={}
        )
        assert policies == [
            retention_cleanup.AccountRetentionPolicy(
                account_id="tenant", **EFFECTIVE, approval_journal_retention_days=90
            )
        ]
        return {"jobs": 0}

    monkeypatch.setattr(retention_cleanup, "run_cleanup", cleanup)
    service = _service({f"retention_{key}": value for key, value in EFFECTIVE.items()})
    assert retention_cleanup.run_scheduled_retention(entitlement_service=service) == {"jobs": 0}


def test_tenant_inherits_the_installation_policy_and_only_installation_admin_can_edit(monkeypatch):
    monkeypatch.setattr(
        settings_retention, "_runtime_env", {"FS_REQUIRED_ENTITLEMENT_SOURCE": OPERATOR}
    )
    service = _service(source=_DelegatedSource())
    calls = []
    tenant = _client(service, calls)

    fetched = tenant.get("/api/settings/retention")
    assert fetched.status_code == 200
    assert fetched.json()["managed"] is True
    assert fetched.json()["settings"] == EFFECTIVE
    body = {"action_logs_days": 60}
    assert tenant.post("/api/settings/retention", json=body).status_code == 403

    mismatched_scope = _client(service, calls, scoped_account_id=DEFAULT_ACCOUNT_ID)
    assert mismatched_scope.post("/api/settings/retention", json=body).status_code == 403
    assert not calls

    installation = _client(service, calls, account_id=DEFAULT_ACCOUNT_ID)
    fetched = installation.get("/api/settings/retention")
    assert fetched.status_code == 200
    assert fetched.json()["managed"] is False
    assert installation.post("/api/settings/retention", json=body).status_code == 200
    assert calls == [body]


def test_wrong_delegated_settings_owner_is_never_visible_or_editable(monkeypatch):
    monkeypatch.setattr(
        settings_retention, "_runtime_env", {"FS_REQUIRED_ENTITLEMENT_SOURCE": OPERATOR}
    )
    calls = []
    client = _client(_service(source=_DelegatedSource("another-account")), calls)

    assert client.get("/api/settings/retention").status_code == 503
    assert client.post("/api/settings/retention", json={"action_logs_days": 60}).status_code == 503
    assert not calls


@pytest.mark.parametrize(
    ("storage_limits", "managed_storage_cleanup"),
    [(None, False), ({"storage_bytes": 2_000}, True), ({}, False)],
)
def test_scheduled_retention_reads_installation_policy_and_keeps_tenant_journal(
    monkeypatch, storage_limits, managed_storage_cleanup
):
    monkeypatch.setattr(
        retention_cleanup, "_runtime_env", {"FS_REQUIRED_ENTITLEMENT_SOURCE": OPERATOR}
    )
    monkeypatch.setattr(
        retention_cleanup, "_table_exists", lambda *_args: _args[-1] == "account_storage_inventory"
    )
    monkeypatch.setattr(
        retention_cleanup,
        "_list_account_ids",
        lambda *_args, **_kwargs: [DEFAULT_ACCOUNT_ID, "tenant"],
    )
    settings_reads = []

    def settings_for(*, account_id, **_kwargs):
        settings_reads.append(account_id)
        if account_id == DEFAULT_ACCOUNT_ID:
            return {**EFFECTIVE, "approval_journal_retention_days": 120}
        return {**dict.fromkeys(EFFECTIVE, 1), "approval_journal_retention_days": 90}

    monkeypatch.setattr(
        retention_cleanup.system_settings_store, "get_retention_settings", settings_for
    )
    cfg = retention_cleanup.RetentionConfig(
        jobs_days=30,
        job_logs_days=30,
        action_logs_days=30,
        events_days=30,
        retry_queue_days=14,
        trash_days=30,
        terminal_job_checkpoints_days=30,
        dry_run=False,
        retention_defaults=dict(EFFECTIVE),
        storage_entitlements=_service(source=_DelegatedSource(storage_limits=storage_limits)),
    )
    cur = SimpleNamespace(execute=lambda _sql: None, fetchall=lambda: [("tenant",)])
    conn = SimpleNamespace(cursor=lambda: nullcontext(cur))

    policies = retention_cleanup._resolve_account_retention_policies(conn, cfg=cfg, cache={})

    tenant = next(policy for policy in policies if policy.account_id == "tenant")
    assert tenant == retention_cleanup.AccountRetentionPolicy(
        account_id="tenant",
        **EFFECTIVE,
        approval_journal_retention_days=90,
        preserve_jobs=True,
        managed_storage_cleanup=managed_storage_cleanup,
    )
    assert settings_reads == [DEFAULT_ACCOUNT_ID, "tenant"]
