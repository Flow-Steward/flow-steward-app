"""Administrators are told about extension install requests (ADR 0084).

A new request tells the installation administrators, in the installation account.

Approving or declining emails the active administrators of the account that asked and
leaves each of them an in-app notification, and nobody else; a decline carries the
reason when one was given. Without system email no email is sent but the in-app
notification is still written, and a failure to tell anyone never fails or undoes the
decision.
"""

from __future__ import annotations

from typing import Any

import pytest

from core.application.auth.installation_admin import INSTALLATION_ACCOUNT_ID
from core.application.extensions.account_enablement import (
    ExtensionAccountEnablementService,
    InMemoryExtensionAccountEnablementStore,
)
from core.application.extensions.install import ExtensionInstallStore
from core.application.extensions.install_request_notifications import (
    AccountAdmin,
    InstallRequestCreatedNotifier,
    InstallRequestDecisionNotifier,
)
from core.application.extensions.install_requests import (
    ExtensionInstallRequestService,
    InMemoryExtensionInstallRequestStore,
)
from core.application.extensions.system_email import render_system_email
from core.application.management.errors import ServiceConflictError
from core.application.management.scope import ScopeContext
from core.application.notifications.in_app import (
    InMemoryUserNotificationStore,
    notify,
)

EXTENSION = "acme.crm-sync"
ACCOUNT_A = "11111111-1111-1111-1111-111111111111"
ACCOUNT_B = "22222222-2222-2222-2222-222222222222"
USER_A = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
INSTALLER = "cccccccc-cccc-cccc-cccc-cccccccccccc"
ANA = "a0000000-0000-0000-0000-00000000000a"
BOB = "b0000000-0000-0000-0000-00000000000b"
CID = "c0000000-0000-0000-0000-00000000000c"
ADMINS = {
    ACCOUNT_A: [
        AccountAdmin(email="ana@a.example", display_name="Ana", locale="lt", user_id=ANA),
        AccountAdmin(email="bob@a.example", display_name="Bob", user_id=BOB),
    ],
    ACCOUNT_B: [AccountAdmin(email="cid@b.example", display_name="Cid", user_id=CID)],
    INSTALLATION_ACCOUNT_ID: [
        AccountAdmin(email="owner@fs.example", display_name="Owner", user_id=INSTALLER)
    ],
}


def _scope(account_id: str) -> ScopeContext:
    user = INSTALLER if account_id == INSTALLATION_ACCOUNT_ID else USER_A
    return ScopeContext(account_id=account_id, principal_type="admin", actor_id="ana", user_id=user)


class _Mailer:
    def __init__(self, *, available: bool = True, fail_for: str = "") -> None:
        self.available = available
        self.fail_for = fail_for
        self.sent: list[dict[str, Any]] = []
        self.admin_lookups: list[str] = []
        self.in_app = InMemoryUserNotificationStore()

    def list_admins(self, account_id: str) -> list[AccountAdmin]:
        self.admin_lookups.append(account_id)
        return list(ADMINS.get(account_id, []))

    def send(self, **values: Any) -> dict[str, Any]:
        if values["recipient"] == self.fail_for:
            raise RuntimeError("provider down")
        self.sent.append(values)
        return {"ok": True, "reason": "sent"}

    def notifier(self) -> InstallRequestDecisionNotifier:
        return InstallRequestDecisionNotifier(
            list_admins=self.list_admins,
            send_email=self.send,
            email_available=lambda: self.available,
            extension_url=lambda extension_id: f"https://fs.example/extensions/{extension_id}",
        )

    def notifier_with_in_app(self, write_in_app: Any = None) -> InstallRequestDecisionNotifier:
        notifier = self.notifier()
        notifier.write_in_app = write_in_app or (lambda **values: notify(self.in_app, **values))
        return notifier

    def in_app_rows(self) -> list[tuple[str, str, str, str, str, str | None]]:
        return [
            (
                row.user_id,
                row.account_id,
                row.notification.kind,
                row.notification.title,
                row.notification.body,
                row.notification.link,
            )
            for row in self.in_app.rows
        ]


def _created_notifier(mailer: _Mailer) -> InstallRequestCreatedNotifier:
    return InstallRequestCreatedNotifier(
        list_admins=mailer.list_admins,
        send_email=mailer.send,
        email_available=lambda: mailer.available,
        requests_url=lambda: "https://fs.example/extensions",
        write_in_app=lambda **values: notify(mailer.in_app, **values),
    )


def _world(notify: Any, notify_request: Any = None) -> dict[str, Any]:
    installs = ExtensionInstallStore()
    installs.account_enablements = InMemoryExtensionAccountEnablementStore()
    requests = InMemoryExtensionInstallRequestStore()
    service = ExtensionInstallRequestService(
        get_store=lambda: requests,
        get_install_store=lambda: installs,
        get_enablement_service=lambda: ExtensionAccountEnablementService(
            get_install_store=lambda: installs,
            get_enablement_store=lambda: installs.account_enablements,
        ),
        catalog_name={EXTENSION: "CRM sync"}.get,
        notify_decision=notify,
        notify_request=notify_request,
    )
    return {"installs": installs, "service": service}


def _installed(world: dict[str, Any]) -> None:
    world["installs"].install(
        extension_id=EXTENSION, version="1.0.0", account_id=INSTALLATION_ACCOUNT_ID
    )


def test_approving_tells_only_the_asking_companys_administrators() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    world["service"].create(EXTENSION, scope=_scope(ACCOUNT_B))
    _installed(world)

    world["service"].approve(request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID))

    assert mailer.admin_lookups == [ACCOUNT_A]
    assert [mail["recipient"] for mail in mailer.sent] == ["ana@a.example", "bob@a.example"]
    assert all(mail["approved"] is True for mail in mailer.sent)
    assert {mail["extension"] for mail in mailer.sent} == {"CRM sync"}
    assert {mail["extension_url"] for mail in mailer.sent} == {
        f"https://fs.example/extensions/{EXTENSION}"
    }
    assert [mail["locale"] for mail in mailer.sent] == ["lt", ""]


def test_declining_carries_the_reason() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))

    world["service"].decline(
        request["id"], reason="Not this year", scope=_scope(INSTALLATION_ACCOUNT_ID)
    )

    assert [mail["recipient"] for mail in mailer.sent] == ["ana@a.example", "bob@a.example"]
    assert {(mail["approved"], mail["reason"]) for mail in mailer.sent} == {
        (False, "Not this year")
    }


def test_the_declined_email_shows_a_reason_only_when_given() -> None:
    _, with_reason = render_system_email(
        "extension_install_request_declined_with_reason",
        extension="CRM sync",
        reason="Not this year",
        display_name="Ana",
    )
    _, without = render_system_email(
        "extension_install_request_declined", extension="CRM sync", display_name="Ana"
    )
    subject, approved = render_system_email(
        "extension_install_request_approved",
        extension="CRM sync",
        extension_url="https://fs.example/extensions/acme.crm-sync",
        display_name="Ana",
    )
    lt_subject, lt_body = render_system_email(
        "extension_install_request_declined_with_reason",
        locale="lt",
        extension="CRM sync",
        reason="Ne šiais metais",
    )

    assert "Your request for CRM sync was declined." in with_reason
    assert "Reason: Not this year" in with_reason
    assert "Reason:" not in without
    assert subject == "CRM sync is now available in your company"
    assert "CRM sync is now available in your company." in approved
    assert "https://fs.example/extensions/acme.crm-sync" in approved
    assert "CRM sync" in lt_subject
    assert "Priežastis: Ne šiais metais" in lt_body


def test_the_sender_picks_the_reason_kind_only_when_one_was_given(monkeypatch) -> None:
    from core.application.extensions import system_email

    kinds: list[str] = []

    def fake_send(kind: str, **_values: Any) -> dict[str, Any]:
        kinds.append(kind)
        return {"ok": True, "reason": "sent"}

    monkeypatch.setattr(system_email, "_send", fake_send)
    for reason in ("Too costly", ""):
        system_email.send_extension_install_request_decided_email(
            recipient="ana@a.example", approved=False, extension="CRM sync", reason=reason
        )
    system_email.send_extension_install_request_decided_email(
        recipient="ana@a.example", approved=True, extension="CRM sync"
    )

    assert kinds == [
        "extension_install_request_declined_with_reason",
        "extension_install_request_declined",
        "extension_install_request_approved",
    ]


def test_without_system_email_nothing_is_sent() -> None:
    mailer = _Mailer(available=False)
    world = _world(mailer.notifier())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    _installed(world)

    approved = world["service"].approve(request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID))

    assert approved["status"] == "approved"
    assert mailer.sent == []
    assert mailer.admin_lookups == []


def test_a_failing_email_still_tells_the_other_administrators() -> None:
    mailer = _Mailer(fail_for="ana@a.example")
    world = _world(mailer.notifier())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))

    declined = world["service"].decline(request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID))

    assert declined["status"] == "declined"
    assert [mail["recipient"] for mail in mailer.sent] == ["bob@a.example"]


@pytest.mark.parametrize("decision", ["approve", "decline"])
def test_a_failing_notification_does_not_fail_or_undo_the_decision(decision) -> None:
    def broken(**_values: Any) -> None:
        raise RuntimeError("database gone")

    world = _world(broken)
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    _installed(world)

    decided = getattr(world["service"], decision)(
        request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID)
    )

    listed = world["service"].list_requests(scope=_scope(ACCOUNT_A))["items"]
    expected = "approved" if decision == "approve" else "declined"
    assert decided["status"] == expected
    assert [item["status"] for item in listed] == [expected]
    if decision == "approve":
        row = world["installs"].account_enablements.get(
            account_id=ACCOUNT_A, extension_id=EXTENSION
        )
        assert row is not None and row.enabled


def test_approving_leaves_an_in_app_notification_for_the_asking_companys_admins_only() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier_with_in_app())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    world["service"].create(EXTENSION, scope=_scope(ACCOUNT_B))
    _installed(world)

    world["service"].approve(request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID))

    message = (
        "extension_install_request_approved",
        "Your request to install CRM sync was approved.",
        "The extension is ready to use.",
        f"/extensions/{EXTENSION}",
    )
    assert mailer.in_app_rows() == [(ANA, ACCOUNT_A, *message), (BOB, ACCOUNT_A, *message)]
    assert [mail["recipient"] for mail in mailer.sent] == ["ana@a.example", "bob@a.example"]


def test_declining_leaves_the_reason_in_the_in_app_notification() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier_with_in_app())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    other = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_B))

    world["service"].decline(
        request["id"], reason="Not this year", scope=_scope(INSTALLATION_ACCOUNT_ID)
    )
    world["service"].decline(other["id"], scope=_scope(INSTALLATION_ACCOUNT_ID))

    assert mailer.in_app_rows() == [
        (
            ANA,
            ACCOUNT_A,
            "extension_install_request_declined",
            "Your request for CRM sync was declined.",
            "Reason: Not this year",
            f"/extensions/{EXTENSION}",
        ),
        (
            BOB,
            ACCOUNT_A,
            "extension_install_request_declined",
            "Your request for CRM sync was declined.",
            "Reason: Not this year",
            f"/extensions/{EXTENSION}",
        ),
        (
            CID,
            ACCOUNT_B,
            "extension_install_request_declined",
            "Your request for CRM sync was declined.",
            "",
            f"/extensions/{EXTENSION}",
        ),
    ]


def test_without_system_email_the_in_app_notification_is_still_written() -> None:
    mailer = _Mailer(available=False)
    world = _world(mailer.notifier_with_in_app())
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    _installed(world)

    world["service"].approve(request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID))

    assert mailer.sent == []
    assert mailer.admin_lookups == [ACCOUNT_A]
    assert [row[0] for row in mailer.in_app_rows()] == [ANA, BOB]


@pytest.mark.parametrize("decision", ["approve", "decline"])
def test_a_failing_in_app_write_keeps_the_decision_and_the_email(decision) -> None:
    def broken(**_values: Any) -> int:
        raise RuntimeError("database gone")

    mailer = _Mailer()
    world = _world(mailer.notifier_with_in_app(broken))
    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))
    _installed(world)

    decided = getattr(world["service"], decision)(
        request["id"], scope=_scope(INSTALLATION_ACCOUNT_ID)
    )

    assert decided["status"] == ("approved" if decision == "approve" else "declined")
    assert [mail["recipient"] for mail in mailer.sent] == ["ana@a.example", "bob@a.example"]


# --- a new request tells the installation administrators -------------------------------


def test_a_new_request_tells_the_installation_administrators_only() -> None:
    mailer = _Mailer()
    world = _world(None, _created_notifier(mailer))

    world["service"].create(EXTENSION, note="please", scope=_scope(ACCOUNT_A))

    assert mailer.admin_lookups == [INSTALLATION_ACCOUNT_ID]
    (row,) = mailer.in_app_rows()
    user_id, account_id, kind, title, body, link = row
    assert (user_id, account_id, kind, body, link) == (
        INSTALLER,
        INSTALLATION_ACCOUNT_ID,
        "extension_install_requested",
        "Note: please",
        "/extensions",
    )
    assert "asks to install CRM sync." in title
    (mail,) = mailer.sent
    assert mail["recipient"] == "owner@fs.example"
    assert (mail["extension"], mail["note"], mail["requests_url"]) == (
        "CRM sync",
        "please",
        "https://fs.example/extensions",
    )


def test_a_repeated_request_tells_nobody_again() -> None:
    mailer = _Mailer()
    world = _world(None, _created_notifier(mailer))
    world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))

    with pytest.raises(ServiceConflictError):
        world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))

    assert len(mailer.in_app_rows()) == 1


def test_without_system_email_the_new_request_is_still_in_the_bell() -> None:
    mailer = _Mailer(available=False)
    world = _world(None, _created_notifier(mailer))

    world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))

    assert len(mailer.in_app_rows()) == 1
    assert mailer.sent == []


def test_a_failing_new_request_notice_does_not_fail_the_request() -> None:
    def broken(**_values: Any) -> None:
        raise RuntimeError("down")

    world = _world(None, broken)

    request = world["service"].create(EXTENSION, scope=_scope(ACCOUNT_A))

    assert request["status"] == "pending"


def test_the_request_email_names_the_company_and_the_note() -> None:
    subject, body = render_system_email(
        "extension_install_requested_with_note",
        locale="en",
        display_name="Owner",
        company="company D",
        requester="Ana",
        extension="CRM sync",
        requests_url="https://fs.example/extensions",
        note="please",
    )

    assert subject == "company D asks to install CRM sync"
    assert "Ana of company D asks to install CRM sync." in body
    assert "Note: please" in body


# --- a person whose role let them ask (ADR 0076 §8c) --------------------------------------

_ASKED = AccountAdmin(email="dan@a.example", display_name="Dan", user_id=USER_A)


def _decide(mailer: _Mailer, account_id: str, requested_by: str) -> list[str]:
    notifier = mailer.notifier()
    notifier.find_requester = lambda _account, user: [_ASKED] if user == USER_A else []
    notifier(
        account_id=account_id,
        extension_id=EXTENSION,
        extension_name="CRM sync",
        approved=True,
        requested_by=requested_by,
    )
    return [mail["recipient"] for mail in mailer.sent]


def test_who_asked_is_told_beside_the_administrators() -> None:
    assert _decide(_Mailer(), ACCOUNT_A, USER_A) == [
        "ana@a.example",
        "bob@a.example",
        "dan@a.example",
    ]


def test_an_administrator_who_asked_is_told_once() -> None:
    assert _decide(_Mailer(), ACCOUNT_A, ANA) == ["ana@a.example", "bob@a.example"]


def test_in_the_installation_account_only_who_asked_is_told() -> None:
    assert _decide(_Mailer(), INSTALLATION_ACCOUNT_ID, USER_A) == ["dan@a.example"]
