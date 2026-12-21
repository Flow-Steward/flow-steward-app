"""System email and workflow emails go out through a connected email extension.

System email uses only the connection a platform administrator chose and
confirmed (``system_email_sender``); its database behaviour is covered in
``tests/integration/test_notification_providers_postgres.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from core.application.auth.principal import ResolvedPrincipal
from core.application.auth.user_admin.notifications import (
    SIGNUP_DELIVERY_WARNING,
    notify_signup_non_blocking,
)
from core.application.extensions import system_email, system_email_sender
from core.application.extensions.event_email import render_event_email
from core.application.management.errors import ServiceForbiddenError
from core.application.management.scope import scope_from_principal
from core.application.notifications import delivery as notification_delivery
from core.application.notifications import dispatch as notification_dispatch
from core.application.workflows.reaction_runtime import _notification_recipients


def _email_extension(**overrides: Any) -> dict[str, Any]:
    return {
        "enabled": True,
        "kind": "notification_provider",
        "external_effects": [{"observability": {"target_kind": "recipient"}}],
        **overrides,
    }


class _Store:
    def __init__(self, connections: list[dict], extensions: dict[str, dict]) -> None:
        self.connections = connections
        self.extensions = extensions

    def list_enabled_extension_connections(self) -> list[dict]:
        return list(self.connections)

    def get_extension(self, key: str) -> dict | None:
        return self.extensions.get(key)


def _connection(connection_id: str, extension_id: str) -> dict[str, Any]:
    return {
        "connection_id": connection_id,
        "extension_id": extension_id,
        "project_id": "11111111-1111-1111-1111-111111111111",
        "account_id": "22222222-2222-2222-2222-222222222222",
    }


def test_the_upgrade_pin_picks_the_oldest_email_connection_as_the_old_rule_did() -> None:
    store = _Store(
        [
            _connection("chat-1", "acme.chat"),
            _connection("mail-old", "acme.mail"),
            _connection("mail-new", "acme.mail"),
        ],
        {
            "acme.chat": _email_extension(
                external_effects=[{"observability": {"target_kind": "channel"}}]
            ),
            "acme.mail": _email_extension(),
        },
    )

    chosen = system_email_sender.legacy_sender_choice(store)

    assert chosen is not None
    assert chosen["connection_id"] == "mail-old"


@pytest.mark.parametrize(
    "extension",
    [
        _email_extension(enabled=False),
        _email_extension(kind="tool_provider"),
    ],
)
def test_a_disabled_or_non_notification_extension_is_never_pinned(extension) -> None:
    store = _Store([_connection("mail", "acme.mail")], {"acme.mail": extension})

    assert system_email_sender.legacy_sender_choice(store) is None


def _available(connection: dict[str, Any]) -> system_email_sender.SenderStatus:
    return system_email_sender.SenderStatus(
        available=True,
        setting=system_email_sender.SenderSetting(
            connection_id=connection["connection_id"],
            extension_install_id="install-mail",
            connection_type="example_mail",
            sender_revision=3,
        ),
        connection={
            **connection,
            "extension_install_id": "install-mail",
            "connection_type": "example_mail",
            "sender_revision": 3,
        },
        extension={"extension_key": "acme.mail", "extension_install_id": "install-mail"},
    )


@pytest.fixture
def chosen_sender(monkeypatch):
    status = _available(_connection("mail", "acme.mail"))
    monkeypatch.setattr(system_email_sender, "sender_status", lambda _bl: status)
    monkeypatch.setattr(
        notification_delivery,
        "build_notification_connection_target",
        lambda _bl, connection: (
            {"connection_id": connection["connection_id"], "config": {"from": "x"}, "secrets": {}},
            {"connection_id": connection["connection_id"], "config": {"from": "x"}, "secrets": {}},
        ),
    )
    return status


def test_a_password_reset_is_delivered_through_the_chosen_connection(
    monkeypatch, chosen_sender
) -> None:
    sent: list[dict[str, Any]] = []

    def deliver(bl, **kwargs):
        sent.append(kwargs)
        return {"status": "delivered"}

    monkeypatch.setattr(notification_delivery, "deliver_direct_notification", deliver)

    result = system_email.send_password_reset_email(
        recipient="Anna@Example.com",
        reset_url="https://fs.example/reset-password?token=t",
        expires_in_minutes=30,
        username="Anna",
        locale="lt-LT",
        bl=object(),
    )

    assert result == {"ok": True, "reason": "sent", "provider": "acme.mail"}
    assert sent[0]["recipients"] == ["anna@example.com"]
    assert sent[0]["event_type"] == "system.password_reset"
    assert sent[0]["subject"] == "Slaptažodžio atkūrimas"
    assert "https://fs.example/reset-password?token=t" in sent[0]["message"]
    assert sent[0]["connection"]["connection_id"] == "mail"
    # The send is built from the checked read and admitted before the call.
    assert sent[0]["prepared_target"].connection_id == "mail"
    assert sent[0]["prepared_target"].runtime_connection["config"] == {"from": "x"}
    assert callable(sent[0]["admission_check"])
    assert sent[0]["payload_sensitive"] is True


def test_module_mail_uses_only_read_only_confirmed_sender_status(monkeypatch) -> None:
    store = object()
    seen = []
    monkeypatch.setattr(system_email, "_platform_store", lambda: store)
    monkeypatch.setattr(
        system_email_sender, "read_setting", lambda received: seen.append(received) or (False, None)
    )
    monkeypatch.setattr(
        system_email_sender,
        "ensure_upgrade_pin",
        lambda _store: pytest.fail("availability must not write"),
    )

    assert system_email.module_system_email_available() is False
    assert seen == [store]


def test_module_mail_combines_confirmed_sender_and_caller_admission(
    monkeypatch, chosen_sender
) -> None:
    monkeypatch.setattr(
        system_email_sender, "sender_status", lambda _store, **kwargs: chosen_sender
    )
    monkeypatch.setattr(system_email_sender, "admission_check", lambda *_args: "")
    calls = []

    def deliver(_store, **kwargs):
        calls.append(kwargs)
        return {"status": "failed", "error_text": kwargs["admission_check"]()}

    monkeypatch.setattr(notification_delivery, "deliver_direct_notification", deliver)
    result = system_email.send_module_system_email(
        recipient="member@example.test",
        subject="Account notice",
        message="Private text",
        admission_check=lambda: False,
        store_factory=object,
    )

    assert result == {"ok": False, "reason": "delivery_not_admitted", "provider": "acme.mail"}
    assert calls[0]["recipient_sensitive"] is True
    assert calls[0]["payload_sensitive"] is True
    assert calls[0]["event_type"] == "system.module_notice"


def test_recipient_sensitive_direct_delivery_exposes_address_only_in_runtime_route(
    monkeypatch,
) -> None:
    from core.application.notifications import sensitive_payload

    captured = {}
    monkeypatch.setattr(
        notification_delivery,
        "_deliver_via_extension",
        lambda **kwargs: captured.update(kwargs) or {},
    )
    recipient = "member@example.test"
    notification_delivery.deliver_direct_notification(
        object(),
        connection=_connection("mail", "acme.mail"),
        extension_key="acme.mail",
        event_type="system.module_notice",
        recipients=[recipient],
        subject="Notice",
        message="Private text",
        payload_sensitive=True,
        recipient_sensitive=True,
    )
    event = captured["event"]
    route = captured["route"]
    assert route["route_config"]["to"] == [recipient]
    assert recipient not in str(sensitive_payload.redact_event(event))
    assert recipient not in str(sensitive_payload.redact_route(route, event))
    assert recipient not in sensitive_payload.scrub("Rejected " + recipient, event)


def test_a_failed_delivery_is_reported_without_raising(monkeypatch, chosen_sender) -> None:
    monkeypatch.setattr(
        notification_delivery,
        "deliver_direct_notification",
        lambda bl, **kwargs: {"status": "failed", "error_text": "smtp refused"},
    )

    result = system_email.send_signup_notification_email(
        recipient="new@example.com", display_name="New", bl=object()
    )

    assert result == {"ok": False, "reason": "send_failed", "provider": "acme.mail"}


def test_a_sender_changed_before_admission_is_reported(monkeypatch, chosen_sender) -> None:
    monkeypatch.setattr(
        notification_delivery,
        "deliver_direct_notification",
        lambda bl, **kwargs: {"status": "failed", "error_text": "system_sender_changed"},
    )

    result = system_email.send_signup_notification_email(
        recipient="new@example.com", display_name="New", bl=object()
    )

    assert result["reason"] == "system_sender_changed"


def test_without_a_confirmed_sender_nothing_is_sent(monkeypatch) -> None:
    monkeypatch.setattr(
        system_email_sender,
        "sender_status",
        lambda _bl: system_email_sender.SenderStatus(available=False, reason="not_selected"),
    )
    monkeypatch.setattr(
        notification_delivery,
        "deliver_direct_notification",
        lambda *_a, **_k: pytest.fail("no sender, no delivery"),
    )

    assert system_email.send_password_reset_email(
        recipient="a@example.com", reset_url="u", expires_in_minutes=5, bl=object()
    ) == {"ok": False, "reason": "disabled_or_unconfigured"}


def test_an_invalid_recipient_is_refused_before_anything_is_sent() -> None:
    assert system_email.send_password_reset_email(
        recipient="not-an-address", reset_url="u", expires_in_minutes=5, bl=_Store([], {})
    ) == {"ok": False, "reason": "invalid_recipient"}


def test_messages_fall_back_to_english_and_name_an_anonymous_reader() -> None:
    subject, body = system_email.render_system_email(
        "email_change_verification",
        locale="de",
        new_email="new@example.com",
        verification_url="https://fs.example/verify-email-change?token=v",
        expires_in_minutes=15,
    )

    assert subject == "Verify your new sign-in email"
    assert body.startswith("Hi there,")
    assert "new@example.com" in body
    assert "15 minutes" in body


def test_availability_is_cached_briefly(monkeypatch) -> None:
    calls: list[int] = []

    def status(_bl):
        calls.append(1)
        return system_email_sender.SenderStatus(available=False, reason="not_selected")

    monkeypatch.setattr(system_email_sender, "sender_status", status)
    ticks = iter([1000.0, 1010.0, 1040.0])
    system_email_sender.clear_availability_cache()

    assert system_email.system_email_available(object(), clock=lambda: next(ticks)) is False
    assert system_email.system_email_available(object(), clock=lambda: next(ticks)) is False
    assert system_email.system_email_available(object(), clock=lambda: next(ticks)) is False
    assert len(calls) == 2
    system_email_sender.clear_availability_cache()


def test_no_email_extension_means_no_signup_warning_but_a_failed_send_warns() -> None:
    def no_email(**_kwargs):
        return {"ok": False, "reason": "disabled_or_unconfigured"}

    def failed(**_kwargs):
        return {"ok": False, "reason": "send_failed"}

    common = {"user_id": "u1", "recipient": "a@example.com", "display_name": "", "locale": "en"}
    assert notify_signup_non_blocking(no_email, **common) is None
    assert notify_signup_non_blocking(failed, **common) == SIGNUP_DELIVERY_WARNING


@pytest.mark.parametrize(
    ("event_type", "subject"),
    [
        ("job.completed", "✅ Workflow completed: invoice_sync"),
        ("job.failed", "❌ Workflow failed: invoice_sync"),
        ("approval.requested", "⚠️ Needs your approval: invoice_sync"),
        ("job.step_blocked", "⚠️ Step blocked: invoice_sync"),
        ("custom.event", "🔔 Workflow notification: invoice_sync"),
    ],
)
def test_every_workflow_event_has_one_layout_and_its_own_heading(event_type, subject) -> None:
    rendered_subject, body = render_event_email(
        {
            "event_type": event_type,
            "workflow_id": "invoice_sync",
            "job_id": "job-7",
            "step_id": "post_invoices",
            "payload": {"task_summary": "Sync invoices", "error": "Timeout"},
        },
        base_url="https://fs.example/",
    )

    assert rendered_subject == subject
    assert "Workflow: invoice_sync" in body
    assert "Task: Sync invoices" in body
    assert "Step: post_invoices" in body
    assert "Error: Timeout" in body
    assert "Open the run: https://fs.example/jobs/job-7" in body


def test_an_automation_resend_is_titled_by_the_event_that_triggered_it() -> None:
    subject, body = render_event_email(
        {
            "event_type": "workflow.automation.notify",
            "workflow_id": "wf",
            "payload": {"source_event_type": "job.failed", "message": "Check the supplier feed"},
        }
    )

    assert subject == "❌ Workflow failed: wf"
    assert body.splitlines()[2] == "Check the supplier feed"
    assert "Open the run" not in body


def test_an_email_extension_gets_the_standard_text_and_a_chat_one_does_not() -> None:
    event = {"event_type": "job.completed", "workflow_id": "wf", "payload": {"message": "hi"}}

    route_config: dict[str, Any] = {}
    emailed = notification_delivery._with_standard_email("recipient", event, route_config)
    assert route_config["subject"] == "✅ Workflow completed: wf"
    assert emailed["payload"]["message"].startswith("✅ Workflow completed")

    kept_subject = {"subject": "Nightly report"}
    notification_delivery._with_standard_email("recipient", event, kept_subject)
    assert kept_subject["subject"] == "Nightly report"

    assert notification_delivery._with_standard_email("channel", event, {}) is event

    system = {"event_type": "system.password_reset", "payload": {"message": "reset"}}
    assert notification_delivery._with_standard_email("recipient", system, {}) is system


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("ops@example.com, anna@example.com", ["ops@example.com", "anna@example.com"]),
        (["ops@example.com", " ", "x@example.com"], ["ops@example.com", "x@example.com"]),
        (None, []),
    ],
)
def test_automation_recipients_accept_a_list_or_comma_separated_text(value, expected) -> None:
    assert _notification_recipients(value) == expected


def test_a_direct_message_names_its_connection_and_recipient(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def deliver(**kwargs):
        captured.update(kwargs)
        return {"status": "delivered"}

    monkeypatch.setattr(notification_delivery, "_deliver_via_extension", deliver)

    notification_delivery.deliver_direct_notification(
        object(),
        connection=_connection("mail", "acme.mail"),
        extension_key="acme.mail",
        event_type="system.password_reset",
        recipients=["anna@example.com"],
        subject="Password reset",
        message="Open the link",
    )

    assert captured["provider"]["provider_config"] == {"extension_key": "acme.mail"}
    assert captured["route"]["route_config"] == {
        "connection_id": "mail",
        "to": ["anna@example.com"],
        "subject": "Password reset",
    }
    assert captured["event"]["event_type"] == "system.password_reset"
    assert captured["event"]["payload"]["message"] == "Open the link"
    assert captured["project_id"] == "11111111-1111-1111-1111-111111111111"


def test_without_a_given_store_the_shared_integration_store_is_used(monkeypatch) -> None:
    from core.infrastructure.db.platform_stores import PlatformIntegrationStore

    store = _Store([_connection("mail", "acme.mail")], {"acme.mail": _email_extension()})
    monkeypatch.setattr(
        PlatformIntegrationStore, "get_shared_instance", classmethod(lambda cls: store)
    )
    seen: list[Any] = []

    def status(bl):
        seen.append(bl)
        return _available(_connection("mail", "acme.mail"))

    monkeypatch.setattr(system_email_sender, "sender_status", status)
    system_email_sender.clear_availability_cache()

    assert system_email.system_email_available() is True
    assert seen == [store]
    system_email_sender.clear_availability_cache()


def test_the_integration_store_can_find_and_deliver() -> None:
    from core.infrastructure.db.platform_stores import PlatformIntegrationStore

    for method in ("list_enabled_extension_connections", "get_extension", "get_project_connection"):
        assert hasattr(PlatformIntegrationStore, method), method


class _ReactionStore:
    def __init__(self, rules: list[dict]) -> None:
        self.rules = rules

    def list_workflow_reactions(self, workflow_id, enabled_only=True, account_id=None):
        return [rule for rule in self.rules if rule["workflow_id"] == workflow_id]

    def get_job(self, job_id):
        return {"id": job_id, "project_id": "p-1", "meta": {"workflow_id": "wf"}}


def _email_rule(event_type: str) -> dict[str, Any]:
    return {
        "workflow_id": "wf",
        "reaction_key": f"mail_{event_type}",
        "event_type": event_type,
        "enabled": True,
        "scope_kind": "workflow",
        "conditions": {},
        "action": {
            "type": "notify",
            "target": "extension_channel",
            "provider_key": "acme.mail",
            "recipients": ["ops@example.com"],
        },
    }


def test_a_finished_job_runs_its_workflow_email_automation(monkeypatch) -> None:
    from core.application.workflows.job_lifecycle_reactions import run_job_lifecycle_reactions

    dispatched: list[dict[str, Any]] = []

    def dispatch(bl, **kwargs):
        dispatched.append(kwargs)
        return [{"status": "delivered"}]

    monkeypatch.setattr(notification_dispatch, "dispatch_project_notification_event", dispatch)
    store = _ReactionStore([_email_rule("job.completed"), _email_rule("job.failed")])

    results = run_job_lifecycle_reactions(
        store,
        event_type="job.completed",
        project_id="p-1",
        workflow_id="wf",
        job_id="job-1",
        event_id="evt",
        payload={"status": "completed"},
        to_json_obj=lambda value: value,
    )

    assert [result.get("executed") for result in results] == [True]
    assert len(dispatched) == 1
    route = dispatched[0]["direct_routes"][0]
    assert route["provider_key"] == "acme.mail"
    assert route["route_config"] == {"to": ["ops@example.com"]}
    assert dispatched[0]["payload"]["source_event_type"] == "job.completed"


def test_waiting_for_approval_runs_the_approval_waiting_automation_only(monkeypatch) -> None:
    from core.application.workflows.job_lifecycle_reactions import run_job_lifecycle_reactions

    dispatched: list[str] = []
    monkeypatch.setattr(
        notification_dispatch,
        "dispatch_project_notification_event",
        lambda bl, **kwargs: dispatched.append(kwargs["event_type"]) or [{"status": "delivered"}],
    )

    run_job_lifecycle_reactions(
        _ReactionStore(
            [
                _email_rule("job.approval_waiting"),
                # Retired and producer names never fire as automation events.
                _email_rule("job.gate_waiting"),
                _email_rule("job.awaiting_approval"),
            ]
        ),
        event_type="job.awaiting_approval",
        project_id="p-1",
        workflow_id="wf",
        job_id="job-1",
        event_id="evt",
        payload={"wait_id": "w-1", "approval_id": "a-1", "reason": "authored"},
        to_json_obj=lambda value: value,
    )

    assert dispatched == ["job.approval_waiting"]


def test_a_reaction_failure_never_reaches_the_job() -> None:
    from core.application.workflows.job_lifecycle_reactions import run_job_lifecycle_reactions

    class _Broken:
        def list_workflow_reactions(self, *_args, **_kwargs):
            raise RuntimeError("db down")

    results = run_job_lifecycle_reactions(
        _Broken(),
        event_type="job.failed",
        project_id="p-1",
        workflow_id="wf",
        job_id="job-1",
        event_id="evt",
        payload={},
        to_json_obj=lambda value: value,
    )

    assert results
    assert results[0]["status"] == "failed"


def test_an_invitation_names_the_inviter_company_role_and_link_on_one_subject_line() -> None:
    subject, body = system_email.render_system_email(
        "account_invitation",
        locale="en",
        inviter="Bob\nBcc: x@evil.test",
        company="Northwind",
        role="operator",
        invitation_url="https://fs.example/invitations/tok",
        expires_in_days=14,
    )

    assert subject == "Bob Bcc: x@evil.test invited you to Northwind"
    assert "\n" not in subject
    assert "invited you to Northwind as operator." in body
    assert "https://fs.example/invitations/tok" in body
    assert "14 days" in body
    lt_subject, _lt_body = system_email.render_system_email(
        "account_invitation",
        locale="lt",
        inviter="Bob",
        company="Northwind",
        role="viewer",
        invitation_url="u",
        expires_in_days=14,
    )
    assert lt_subject == "Bob pakvietė jus į Northwind"


def test_the_address_in_use_notice_names_the_address_and_carries_no_link() -> None:
    subject, body = system_email.render_system_email(
        "email_address_in_use", locale="en", email="taken@example.com"
    )

    assert subject == "Your email address was entered for another sign-in"
    assert "taken@example.com" in body
    assert "http" not in body


def _admin_request_scope(auth_source: str, *scopes: str):
    """The scope of an admin's request, built from the authenticated principal."""
    return scope_from_principal(
        ResolvedPrincipal(
            username="admin@example.com",
            roles=["admin"],
            scopes=list(scopes),
            auth_source=auth_source,
        ).to_scope_dict()
    )


@pytest.mark.parametrize("auth_source", ["pat", "token", "oauth"])
@pytest.mark.parametrize("scopes", [(), ("read:*",), ("projects.write", "*:*", "secrets:write")])
def test_an_admins_token_without_admin_all_is_not_a_platform_administrator(
    monkeypatch, auth_source, scopes
) -> None:
    scope = _admin_request_scope(auth_source, *scopes)
    setting = system_email_sender.SenderSetting(connection_id="noreply")
    monkeypatch.setattr(system_email_sender, "read_setting", lambda _bl: (True, setting))

    assert system_email_sender.is_platform_admin(scope) is False
    with pytest.raises(ServiceForbiddenError, match="platform administrator"):
        system_email_sender.select_sender(object(), scope, "other")
    with pytest.raises(ServiceForbiddenError, match="system email"):
        system_email_sender.require_sender_change_allowed(object(), scope, connection_id="noreply")


def test_an_admin_session_and_an_admin_all_token_are_platform_administrators() -> None:
    for scope in (
        _admin_request_scope("local"),
        _admin_request_scope("external", "read:*"),
        _admin_request_scope("pat", "admin:all"),
        scope_from_principal(None),
    ):
        assert system_email_sender.is_platform_admin(scope) is True
