"""People are told about extension install requests (ADR 0084).

A new request tells the active administrators of the account it was made in. Approving
or declining tells the person who asked, by email and in-app, and nobody else; a decline
carries the reason when one was given. Without system email no email is sent but the
in-app notification is still written, and a failure to tell anyone never fails or undoes
the decision.
"""

from __future__ import annotations

from typing import Any

import pytest

from core.application.auth.installation_admin import INSTALLATION_ACCOUNT_ID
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
DAN = "d0000000-0000-0000-0000-00000000000d"
EVE = "e0000000-0000-0000-0000-00000000000e"
PEOPLE = (
    AccountAdmin(email="dan@a.example", display_name="Dan", locale="lt", user_id=DAN),
    AccountAdmin(email="eve@b.example", display_name="Eve", user_id=EVE),
)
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


def _asker(account_id: str) -> ScopeContext:
    """A person whose role in one of the account's places lets them ask."""
    return ScopeContext(
        account_id=account_id,
        principal_type="viewer",
        actor_id="dan",
        user_id=DAN if account_id == ACCOUNT_A else EVE,
        permissions=frozenset({"registry.read"}),
        project_permissions={"project-x": frozenset({"extensions.request"})},
    )


def _find_requester(_account_id: str, user_id: str) -> list[AccountAdmin]:
    return [person for person in PEOPLE if person.user_id == user_id]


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
            find_requester=_find_requester,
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
    requests = InMemoryExtensionInstallRequestStore()
    service = ExtensionInstallRequestService(
        get_store=lambda: requests,
        get_install_store=lambda: installs,
        catalog_name={EXTENSION: "CRM sync"}.get,
        notify_decision=notify,
        notify_request=notify_request,
    )
    return {"installs": installs, "service": service}


def _installed(world: dict[str, Any]) -> None:
    """Each asking company's administrator installed it for that company (section 12)."""
    for account_id in (ACCOUNT_A, ACCOUNT_B, INSTALLATION_ACCOUNT_ID):
        world["installs"].install(extension_id=EXTENSION, version="1.0.0", account_id=account_id)


def test_approving_tells_only_the_person_who_asked() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier())
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    world["service"].create(EXTENSION, scope=_asker(ACCOUNT_B))
    _installed(world)

    world["service"].approve(request["id"], scope=_scope(ACCOUNT_A))

    assert mailer.admin_lookups == []
    assert [mail["recipient"] for mail in mailer.sent] == ["dan@a.example"]
    assert all(mail["approved"] is True for mail in mailer.sent)
    assert {mail["extension"] for mail in mailer.sent} == {"CRM sync"}
    assert {mail["extension_url"] for mail in mailer.sent} == {
        f"https://fs.example/extensions/{EXTENSION}"
    }
    assert [mail["locale"] for mail in mailer.sent] == ["lt"]


def test_declining_carries_the_reason() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier())
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))

    world["service"].decline(request["id"], reason="Not this year", scope=_scope(ACCOUNT_A))

    assert [mail["recipient"] for mail in mailer.sent] == ["dan@a.example"]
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
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    _installed(world)

    approved = world["service"].approve(request["id"], scope=_scope(ACCOUNT_A))

    assert approved["status"] == "approved"
    assert mailer.sent == []
    assert mailer.admin_lookups == []


def test_a_failing_email_still_tells_the_other_administrators() -> None:
    mailer = _Mailer(fail_for="ana@a.example")
    world = _world(None, _created_notifier(mailer))

    created = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))

    assert created["status"] == "pending"
    assert [mail["recipient"] for mail in mailer.sent] == ["bob@a.example"]


@pytest.mark.parametrize("decision", ["approve", "decline"])
def test_a_failing_notification_does_not_fail_or_undo_the_decision(decision) -> None:
    def broken(**_values: Any) -> None:
        raise RuntimeError("database gone")

    world = _world(broken)
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    _installed(world)

    decided = getattr(world["service"], decision)(request["id"], scope=_scope(ACCOUNT_A))

    listed = world["service"].list_requests(scope=_scope(ACCOUNT_A))["items"]
    expected = "approved" if decision == "approve" else "declined"
    assert decided["status"] == expected
    assert [item["status"] for item in listed] == [expected]
    if decision == "approve":
        assert world["installs"].get(extension_id=EXTENSION, account_id=ACCOUNT_A) is not None


def test_approving_leaves_an_in_app_notification_for_who_asked_only() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier_with_in_app())
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    world["service"].create(EXTENSION, scope=_asker(ACCOUNT_B))
    _installed(world)

    world["service"].approve(request["id"], scope=_scope(ACCOUNT_A))

    message = (
        "extension_install_request_approved",
        "Your request to install CRM sync was approved.",
        "The extension is ready to use.",
        f"/extensions/{EXTENSION}",
    )
    assert mailer.in_app_rows() == [(DAN, ACCOUNT_A, *message)]
    assert [mail["recipient"] for mail in mailer.sent] == ["dan@a.example"]


def test_declining_leaves_the_reason_in_the_in_app_notification() -> None:
    mailer = _Mailer()
    world = _world(mailer.notifier_with_in_app())
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    other = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_B))

    world["service"].decline(request["id"], reason="Not this year", scope=_scope(ACCOUNT_A))
    world["service"].decline(other["id"], scope=_scope(ACCOUNT_B))

    assert mailer.in_app_rows() == [
        (
            DAN,
            ACCOUNT_A,
            "extension_install_request_declined",
            "Your request for CRM sync was declined.",
            "Reason: Not this year",
            f"/extensions/{EXTENSION}",
        ),
        (
            EVE,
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
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    _installed(world)

    world["service"].approve(request["id"], scope=_scope(ACCOUNT_A))

    assert mailer.sent == []
    assert [row[0] for row in mailer.in_app_rows()] == [DAN]


@pytest.mark.parametrize("decision", ["approve", "decline"])
def test_a_failing_in_app_write_keeps_the_decision_and_the_email(decision) -> None:
    def broken(**_values: Any) -> int:
        raise RuntimeError("database gone")

    mailer = _Mailer()
    world = _world(mailer.notifier_with_in_app(broken))
    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))
    _installed(world)

    decided = getattr(world["service"], decision)(request["id"], scope=_scope(ACCOUNT_A))

    assert decided["status"] == ("approved" if decision == "approve" else "declined")
    assert [mail["recipient"] for mail in mailer.sent] == ["dan@a.example"]


# --- a new request tells the administrators of its own account -------------------------------


def test_a_new_request_tells_only_the_administrators_of_its_own_account() -> None:
    mailer = _Mailer()
    world = _world(None, _created_notifier(mailer))

    world["service"].create(EXTENSION, note="please", scope=_asker(ACCOUNT_A))

    assert mailer.admin_lookups == [ACCOUNT_A]
    rows = mailer.in_app_rows()
    assert [(row[0], row[1]) for row in rows] == [(ANA, ACCOUNT_A), (BOB, ACCOUNT_A)]
    assert {row[2:] for row in rows} == {
        (
            "extension_install_requested",
            "A person in your company asks to install CRM sync.",
            "Note: please",
            "/extensions",
        )
    }
    assert [mail["recipient"] for mail in mailer.sent] == ["ana@a.example", "bob@a.example"]
    assert {(mail["extension"], mail["note"], mail["requests_url"]) for mail in mailer.sent} == {
        ("CRM sync", "please", "https://fs.example/extensions")
    }


def test_a_repeated_request_tells_nobody_again() -> None:
    mailer = _Mailer()
    world = _world(None, _created_notifier(mailer))
    world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))

    with pytest.raises(ServiceConflictError):
        world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))

    assert [row[0] for row in mailer.in_app_rows()] == [ANA, BOB]


def test_without_system_email_the_new_request_is_still_in_the_bell() -> None:
    mailer = _Mailer(available=False)
    world = _world(None, _created_notifier(mailer))

    world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))

    assert [row[0] for row in mailer.in_app_rows()] == [ANA, BOB]
    assert mailer.sent == []


def test_a_failing_new_request_notice_does_not_fail_the_request() -> None:
    def broken(**_values: Any) -> None:
        raise RuntimeError("down")

    world = _world(None, broken)

    request = world["service"].create(EXTENSION, scope=_asker(ACCOUNT_A))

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


def test_a_person_who_left_the_account_is_not_told() -> None:
    mailer = _Mailer()
    notifier = mailer.notifier()
    notifier(
        account_id=ACCOUNT_A,
        extension_id=EXTENSION,
        extension_name="CRM sync",
        approved=True,
        requested_by=USER_A,
    )

    assert mailer.sent == []
