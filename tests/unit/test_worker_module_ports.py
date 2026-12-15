"""The system email and public base URL ports the worker role hands platform modules.

ADR 0082: these two ports live in the worker role; the control role does not offer them.
"""

from __future__ import annotations

import pytest

from core.application.settings import artifact_storage_quota
from core.entrypoints.cli import control_process, worker_process
from core.infrastructure.platform_modules import loader as platform_modules
from core.infrastructure.platform_modules import module_jobs
from core.infrastructure.runtime import entrypoint_db_adapters

DSN = "postgresql://flow@db.invalid/flow"


def _worker_ports(monkeypatch) -> dict:
    """Run the worker's module registration with no modules and return its ports."""
    calls: list[dict] = []
    monkeypatch.setattr(
        platform_modules,
        "register_platform_modules_for_role",
        lambda _role, **kwargs: calls.append(kwargs) or (),
    )
    monkeypatch.setattr(module_jobs, "postgres_connector", lambda _dsn: None)
    monkeypatch.setattr(
        artifact_storage_quota, "configure_artifact_storage_quota", lambda *_a, **_k: None
    )
    monkeypatch.setattr(worker_process, "_WORKER_ENTITLEMENT_SERVICE", None)
    monkeypatch.setattr(worker_process, "_WORKER_MODULE_JOBS", None)

    worker_process._register_worker_platform_modules({"fs_db_dsn": DSN})

    return calls[0]["services"]


def test_the_worker_hands_modules_the_email_and_base_url_ports(monkeypatch) -> None:
    services = _worker_ports(monkeypatch)

    assert callable(services["system_email"])
    assert callable(services["public_base_url"])
    # The control role does not offer them.
    control_ports = control_process._control_module_ports(DSN)
    assert "system_email" not in control_ports
    assert "public_base_url" not in control_ports


def test_the_system_email_port_sends_a_module_notice_through_one_lazy_store(
    monkeypatch,
) -> None:
    from core.application.extensions import system_email

    stores: list[object] = []
    monkeypatch.setattr(
        entrypoint_db_adapters,
        "create_integration_store",
        lambda dsn: stores.append(("store", dsn)) or stores[-1],
    )
    sent: list[dict] = []

    def send(kind, **kwargs):
        sent.append({"kind": kind, **kwargs})
        return {"ok": True}

    monkeypatch.setattr(system_email, "_send_message", send)
    port = _worker_ports(monkeypatch)["system_email"]

    # A refused message never opens the store.
    assert port(recipient="not an address", subject="Hi", message="Body") == {
        "ok": False,
        "reason": "invalid_recipient",
    }
    assert port(recipient="ada@example.test", subject="  ", message="Body") == {
        "ok": False,
        "reason": "invalid_message",
    }
    assert stores == []

    assert port(recipient="ada@example.test", subject=" Sign-in \n changed ", message="Body") == {
        "ok": True
    }
    assert port(recipient="bob@example.test", subject="Again", message="Body") == {"ok": True}

    assert stores == [("store", entrypoint_db_adapters.resolve_platform_dsn(DSN))]
    assert [(item["kind"], item["recipient"], item["subject"]) for item in sent] == [
        ("module_notice", "ada@example.test", "Sign-in changed"),
        ("module_notice", "bob@example.test", "Again"),
    ]
    assert all(item["store"] is stores[0] for item in sent)
    assert all(item["recipient_sensitive"] is True for item in sent)


def test_a_failing_system_email_send_is_reported_not_raised(monkeypatch) -> None:
    from core.application.extensions import system_email

    monkeypatch.setattr(entrypoint_db_adapters, "create_integration_store", lambda _dsn: object())

    def fail(*_args, **_kwargs):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(system_email, "_send_message", fail)
    port = _worker_ports(monkeypatch)["system_email"]

    assert port(recipient="ada@example.test", subject="Hi", message="Body") == {
        "ok": False,
        "reason": "send_failed",
    }


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("https://fs.example.test:443/app/", "https://fs.example.test"),
        ("http://fs.example.test:8080", "http://fs.example.test:8080"),
        ("https://user:pw@fs.example.test", ""),
        ("ftp://fs.example.test", ""),
        ("", ""),
    ],
)
def test_the_public_base_url_port_reads_the_configured_public_origin_at_call_time(
    monkeypatch, configured: str, expected: str
) -> None:
    monkeypatch.delenv("FS_PUBLIC_BASE_URL", raising=False)
    port = _worker_ports(monkeypatch)["public_base_url"]
    monkeypatch.setenv("FS_PUBLIC_BASE_URL", configured)

    assert port() == expected
