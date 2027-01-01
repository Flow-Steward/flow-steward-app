"""A redriven notification dispatch is delivered, once, and ends in a real status.

Runs on the canonical PostgreSQL schema with a real extension process (the
fixture provider of ``test_notification_providers_postgres``). The operator's
redrive and the worker's sweep are the ones the product composes; nothing is
sent outside the test.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import psycopg
import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.management.command_service_runtime import EventCommandService
from core.application.management.errors import ServiceConflictError
from core.application.management.scope import ScopeContext
from core.application.notifications.dispatch import dispatch_project_notification_event
from core.application.workflows import domain_event_runtime
from core.entrypoints.cli import worker_event_ingress
from core.infrastructure.db.platform_stores import PlatformInboundPollingStore
from tests.integration.test_notification_providers_postgres import (  # noqa: F401
    EXT,
    World,
    _connection,
    _route,
    world,
)

pytestmark = [pytest.mark.integration, pytest.mark.xdist_group("notification_providers")]

#: The provider refused and says nothing was sent: a retry is safe.
REFUSED = {
    "ok": False,
    "delivered": False,
    "error": "rate_limited",
    "definitely_no_external_effect": True,
}
#: The provider failed without saying whether the message went out.
UNKNOWN = {"ok": False, "delivered": False, "error": "gateway closed the connection"}

OPERATOR = ScopeContext(
    account_id=DEFAULT_ACCOUNT_ID,
    principal_type="operator",
    actor_id="operator-1",
)


class Redrive:
    """One tracked event, the operator's button and the worker's sweep."""

    def __init__(self, world: World, store: Any) -> None:  # noqa: F811
        self.world = world
        self.store = store
        self.event_id = f"evt-{uuid4().hex}"
        self.sweep = worker_event_ingress.build_provider_event_dispatch_sweep()

    def dispatch(self, routes: list[dict[str, Any]], **kwargs: Any) -> list[dict[str, Any]]:
        return dispatch_project_notification_event(
            self.store,
            project_id=self.world.project_id,
            event_type="job.failed",
            severity="error",
            payload={"summary": "Invoice sync failed"},
            event_id=self.event_id,
            account_id=DEFAULT_ACCOUNT_ID,
            ignore_filters=True,
            **{"direct_routes": routes, **kwargs},
        )

    def press_redrive(self) -> dict[str, Any]:
        return (
            EventCommandService(
                get_logger=lambda: self.store,
                resolve_domain_event_by_ref=lambda store, ref, **kwargs: (
                    domain_event_runtime.resolve_domain_event_by_ref(
                        store, ref, default_account_id=DEFAULT_ACCOUNT_ID, **kwargs
                    )
                ),
                to_json_obj=lambda value: value,
                serialize_domain_event_datetime=domain_event_runtime.serialize_domain_event_datetime,
            )
            .redrive_event(self.event_id, scope=OPERATOR)
            .dump()
        )

    def dispatch_row(self) -> dict[str, Any]:
        [row] = self.store.list_event_dispatches(event_id=self.event_id)
        return row

    def event_status(self) -> str:
        return self.store.get_domain_event(self.event_id)["status"]

    def sent(self) -> int:
        return len(self.world.mixed.requests())

    def age(self, seconds: int, **values: Any) -> None:
        """Move the dispatch back in time; its trigger would otherwise stamp now."""
        with psycopg.connect(self.world.dsn, autocommit=True) as conn:
            conn.execute("SET session_replication_role = replica")
            conn.execute(
                "UPDATE event_dispatches SET status = COALESCE(%s, status), "
                "updated_at = now() - make_interval(secs => %s) WHERE event_id = %s",
                (values.get("status"), seconds, self.event_id),
            )


@pytest.fixture
def redrive(world: World, monkeypatch) -> Iterator[Redrive]:  # noqa: F811
    monkeypatch.setattr(worker_event_ingress, "CONFIG", {"fs_db_dsn": world.dsn})
    with PlatformInboundPollingStore.dedicated(world.dsn) as store:
        yield Redrive(world, store)


def _chat_route(world: World) -> dict[str, Any]:  # noqa: F811
    chat = _connection(world, "chat", connection_type="example_chat")
    route = _route(f"extension_channel:{EXT}:ops", connection_id=chat, channel_id="ops")
    return {**route, "display_name": f"{EXT}:ops", "severity": "info"}


def _set_connection(world: World, name: str, *, enabled: bool) -> None:  # noqa: F811
    world.sql(
        "UPDATE project_connections SET enabled = %s WHERE connection_id = %s",
        (enabled, world.connections[name]),
    )


def test_the_worker_delivers_a_redriven_dispatch(redrive: Redrive) -> None:
    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)])
    assert (redrive.sent(), redrive.event_status()) == (0, "failed")
    redrive.world.mixed.enabled = True

    accepted = redrive.press_redrive()
    assert accepted["status"] == "accepted"
    assert redrive.dispatch_row()["status"] == "queued"

    redrive.sweep()

    assert redrive.sent() == 1, "the operator was told the redrive was accepted"
    assert redrive.dispatch_row()["status"] == "succeeded"
    assert redrive.event_status() == "succeeded"


def test_a_provider_refusal_is_recorded_as_failed_and_can_be_redriven(redrive: Redrive) -> None:
    redrive.world.mixed.plan([REFUSED])
    redrive.dispatch([_chat_route(redrive.world)])
    assert (redrive.sent(), redrive.event_status()) == (1, "failed")

    redrive.press_redrive()
    redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (2, "succeeded")


def test_a_final_refusal_is_recorded_and_can_be_redriven_once_repaired(redrive: Redrive) -> None:
    route = _chat_route(redrive.world)
    _set_connection(redrive.world, "chat", enabled=False)
    redrive.dispatch([route])
    assert (redrive.sent(), redrive.event_status()) == (0, "dead_lettered")
    _set_connection(redrive.world, "chat", enabled=True)

    redrive.press_redrive()
    redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")


def test_two_workers_deliver_a_redriven_dispatch_once(redrive: Redrive) -> None:
    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)])
    redrive.world.mixed.enabled = True
    redrive.press_redrive()

    start = threading.Barrier(2)

    def worker() -> None:
        start.wait(timeout=30)
        redrive.sweep()

    workers = [threading.Thread(target=worker) for _ in range(2)]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join(timeout=120)

    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")


def test_a_dispatch_is_taken_by_one_worker_only(redrive: Redrive) -> None:
    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)])
    redrive.press_redrive()

    with PlatformInboundPollingStore.dedicated(redrive.world.dsn) as other:
        taken = [redrive.store.claim_queued_event_dispatch(), other.claim_queued_event_dispatch()]

    assert [row and row["status"] for row in taken] == ["dispatching", None]


def test_a_message_that_may_have_arrived_is_not_sent_again(redrive: Redrive) -> None:
    redrive.world.mixed.plan([UNKNOWN])
    redrive.dispatch([_chat_route(redrive.world)])
    assert (redrive.sent(), redrive.event_status()) == (1, "failed")

    redrive.press_redrive()
    redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (1, "failed")
    row = redrive.dispatch_row()
    assert row["reason_code"] == "delivery_outcome_unknown"
    assert "may have reached the recipient" in row["reason_detail"]


def test_a_redrive_that_fails_again_ends_failed_and_can_be_repeated(redrive: Redrive) -> None:
    redrive.world.mixed.plan([REFUSED, REFUSED, REFUSED])
    redrive.dispatch([_chat_route(redrive.world)])

    statuses = []
    for _ in range(3):
        redrive.press_redrive()
        redrive.sweep()
        statuses.append(redrive.event_status())

    # The third attempt is the last automatic one; the operator may still go on.
    assert statuses == ["failed", "dead_lettered", "succeeded"]
    assert redrive.sent() == 4


def test_an_interrupted_delivery_ends_failed_without_a_second_message(redrive: Redrive) -> None:
    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)])
    redrive.world.mixed.enabled = True
    redrive.press_redrive()
    redrive.age(14 * 60, status="dispatching")
    redrive.sweep()
    assert redrive.dispatch_row()["status"] == "dispatching", "it may still be running"

    redrive.age(16 * 60)
    redrive.sweep()

    row = redrive.dispatch_row()
    assert (row["status"], row["reason_code"]) == ("failed", "redrive_interrupted")
    assert (redrive.sent(), redrive.event_status()) == (0, "failed")


def test_a_redrive_left_from_long_ago_is_ended_instead_of_sent(redrive: Redrive) -> None:
    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)])
    redrive.world.mixed.enabled = True
    redrive.press_redrive()
    redrive.age(2 * 60 * 60)

    redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (0, "failed")
    assert redrive.dispatch_row()["reason_code"] == "redrive_expired"

    redrive.press_redrive()
    redrive.sweep()
    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")


def test_a_sensitive_message_is_not_sent_as_placeholders(redrive: Redrive) -> None:
    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)], payload_sensitive=True)
    redrive.world.mixed.enabled = True

    redrive.press_redrive()
    redrive.sweep()

    row = redrive.dispatch_row()
    assert (row["status"], row["reason_code"]) == ("dead_lettered", "delivery_content_not_kept")
    assert (redrive.sent(), redrive.event_status()) == (0, "dead_lettered")


def _saved_route(redrive: Redrive) -> str:
    chat = _connection(redrive.world, "chat", connection_type="example_chat")
    redrive.world.sql(
        "INSERT INTO providers (provider_key, provider_type_id, display_name, implementation_kind)"
        " SELECT %s, id, 'Fixture', 'extension' FROM provider_types"
        " WHERE key = 'notification_provider' ON CONFLICT (provider_key) DO NOTHING",
        (EXT,),
    )
    redrive.store.save_notification_routes(
        redrive.world.project_id,
        [
            {
                "route_key": "ops-alerts",
                "display_name": "Ops alerts",
                "event_type": "*",
                "severity": "any",
                "provider_key": EXT,
                "route_config": {"connection_id": chat, "channel_id": "ops"},
                "enabled": True,
            }
        ],
    )
    [route] = redrive.store.list_notification_routes(project_id=redrive.world.project_id)
    return str(route["route_id"])


def test_a_configured_route_is_used_as_it_is_now(redrive: Redrive) -> None:
    route_id = _saved_route(redrive)
    redrive.world.mixed.enabled = False
    redrive.dispatch([], direct_routes=None, route_ids=[route_id])
    redrive.world.mixed.enabled = True

    redrive.world.sql("UPDATE notification_routes SET enabled = false WHERE id = %s", (route_id,))
    redrive.press_redrive()
    redrive.sweep()
    assert (redrive.sent(), redrive.dispatch_row()["reason_code"]) == (
        0,
        "notification_route_disabled",
    )

    redrive.world.sql("UPDATE notification_routes SET enabled = true WHERE id = %s", (route_id,))
    redrive.press_redrive()
    redrive.sweep()
    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")


def test_a_deleted_route_ends_the_redrive(redrive: Redrive) -> None:
    route_id = _saved_route(redrive)
    redrive.world.mixed.enabled = False
    redrive.dispatch([], direct_routes=None, route_ids=[route_id])
    redrive.world.mixed.enabled = True
    redrive.world.sql("DELETE FROM notification_routes WHERE id = %s", (route_id,))

    redrive.press_redrive()
    redrive.sweep()

    row = redrive.dispatch_row()
    assert (row["status"], row["reason_code"]) == ("dead_lettered", "notification_route_missing")
    assert redrive.sent() == 0


def test_a_delivered_event_cannot_be_redriven(redrive: Redrive) -> None:
    redrive.dispatch([_chat_route(redrive.world)])
    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")

    with pytest.raises(ServiceConflictError):
        redrive.press_redrive()


def test_a_failing_provider_event_sweep_does_not_stop_a_redrive(
    redrive: Redrive, monkeypatch
) -> None:
    from core.application.workflows import provider_event_delivery

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("provider event sweep failed")

    redrive.world.mixed.enabled = False
    redrive.dispatch([_chat_route(redrive.world)])
    redrive.world.mixed.enabled = True
    redrive.press_redrive()
    monkeypatch.setattr(provider_event_delivery, "sweep_pending_provider_event_dispatches", broken)

    with pytest.raises(RuntimeError, match="provider event sweep failed"):
        redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")


def _switch_connection(redrive: Redrive, route_id: str) -> None:
    other = _connection(redrive.world, "chat2", connection_type="example_chat")
    redrive.world.sql(
        "UPDATE notification_routes SET route_config_jsonb = "
        "jsonb_set(route_config_jsonb, '{connection_id}', to_jsonb(%s::text)) WHERE id = %s",
        (other, route_id),
    )


@pytest.mark.parametrize("old_connection_deleted", [False, True])
def test_another_connection_does_not_repeat_a_message_that_may_have_arrived(
    redrive: Redrive, old_connection_deleted: bool
) -> None:
    route_id = _saved_route(redrive)
    redrive.world.mixed.plan([UNKNOWN])
    redrive.dispatch([], direct_routes=None, route_ids=[route_id])
    assert (redrive.sent(), redrive.event_status()) == (1, "failed")
    _switch_connection(redrive, route_id)
    if old_connection_deleted:
        redrive.world.sql(
            "DELETE FROM project_connections WHERE connection_id = %s",
            (redrive.world.connections["chat"],),
        )

    redrive.press_redrive()
    redrive.sweep()

    row = redrive.dispatch_row()
    assert (row["status"], row["reason_code"]) == ("failed", "delivery_outcome_unknown")
    assert redrive.sent() == 1


def test_another_connection_sends_a_message_that_surely_did_not_arrive(redrive: Redrive) -> None:
    route_id = _saved_route(redrive)
    redrive.world.mixed.plan([REFUSED])
    redrive.dispatch([], direct_routes=None, route_ids=[route_id])
    assert (redrive.sent(), redrive.event_status()) == (1, "failed")
    _switch_connection(redrive, route_id)

    redrive.press_redrive()
    redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (2, "succeeded")


def test_another_connection_does_not_repeat_a_delivery_that_was_not_recorded(
    redrive: Redrive, monkeypatch
) -> None:
    route_id = _saved_route(redrive)
    redrive.world.mixed.enabled = False
    redrive.dispatch([], direct_routes=None, route_ids=[route_id])
    redrive.world.mixed.enabled = True
    redrive.press_redrive()

    def unrecorded(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("the worker stopped")

    with monkeypatch.context() as stopped:
        stopped.setattr(PlatformInboundPollingStore, "record_event_delivery_attempt", unrecorded)
        redrive.sweep()
    assert (redrive.sent(), redrive.dispatch_row()["status"]) == (1, "dispatching")
    redrive.age(16 * 60)
    redrive.sweep()
    assert redrive.dispatch_row()["reason_code"] == "redrive_interrupted"
    _switch_connection(redrive, route_id)

    redrive.press_redrive()
    redrive.sweep()

    assert (redrive.sent(), redrive.event_status()) == (1, "succeeded")
