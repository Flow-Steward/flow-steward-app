"""Retention of the event ledger and of every other copy of a provider event.

A polled mail is written to the event ledger as well as to the provider inbox, and
a notification about it adds a delivery attempt, a delivery-log entry and an
extension-call entry, all with the sender and subject. They go with the job-log
window. Pending, recent and audit records stay, and the same mail polled again
sends and starts nothing.
"""

from __future__ import annotations

import functools
import json
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.management.command_models_api_inputs import ProviderEventIngestInput
from core.application.management.command_services_event import EventCommandService
from core.application.notifications import dispatch as notifications
from core.application.tooling.ops import retention_cleanup
from core.application.workflows import provider_event_delivery as delivery
from core.infrastructure.db.platform_stores import PlatformInboundPollingStore

pytestmark = pytest.mark.integration

PROVIDER = "fixture.mail"
EVENT = "fixture.mail.received"
ROUTE = {"route_key": "team-chat", "provider_key": "fixture-chat"}
DAYS = 30
NOTHING = {
    "provider_events": 0,
    "ledger_events": 0,
    "notification_logs": 0,
    "invocation_contents": 0,
}


class Mailbox:
    """One project whose mail connection is polled and whose events notify a chat."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.project_id = str(uuid4())
        self.sender = f"customer-{uuid4().hex}@example.com"
        self.sent: list[str] = []
        self.sql(
            "INSERT INTO projects (id, name, account_id) VALUES (%s, %s, %s)",
            (self.project_id, f"Ledger retention {self.project_id}", DEFAULT_ACCOUNT_ID),
        )
        [(self.bundle_id,)] = self.sql(
            "INSERT INTO extension_bundles (extension_key, kind, bundle_root, manifest_path) "
            "VALUES (%s, 'notification_provider', '/fixture', '/fixture/manifest.json') "
            "RETURNING id",
            (f"fixture-chat-{self.project_id}",),
        )

    def sql(self, query: Any, params: tuple = ()) -> list[tuple]:
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            cur = conn.execute(query, params)
            return list(cur.fetchall()) if cur.description else []

    @property
    def payload(self) -> dict[str, str]:
        return {"message_id": "m1", "from": self.sender, "subject": f"Order of {self.sender}"}

    def deliver(self, *, bl: Any, event: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        """The chat extension: log the call as the delivery runtime does, then answer."""
        self.sent.append(event["event_id"])
        self.sql(
            "INSERT INTO extension_invocation_logs (bundle_id, invocation_type, status, "
            "request_jsonb, response_jsonb, error_text, request_context_jsonb, account_id) "
            "VALUES (%s, 'notification_provider_deliver', 'ok', %s, %s, %s, %s, %s)",
            (
                self.bundle_id,
                json.dumps({"event": event}),
                json.dumps({"status": "succeeded", "echo": event["payload"]}),
                f"delivered {self.sender}",
                json.dumps({"event_id": event["event_id"]}),
                DEFAULT_ACCOUNT_ID,
            ),
        )
        return {"status": "delivered", "response": {"echo": event["payload"]}}

    def poll(self) -> None:
        """One poll that returns the mail: record it, then notify the chat."""
        with PlatformInboundPollingStore.dedicated(self.dsn) as store:
            EventCommandService(
                get_logger=lambda: store,
                resolve_domain_event_by_ref=lambda *_a, **_k: None,
                to_json_obj=lambda value: value if isinstance(value, dict) else {},
                serialize_domain_event_datetime=lambda value: str(value or ""),
                dispatch_project_notification_event=functools.partial(
                    notifications.dispatch_project_notification_event, direct_routes=[ROUTE]
                ),
            ).ingest_provider_events(
                ProviderEventIngestInput(
                    provider_key=PROVIDER,
                    project_id=self.project_id,
                    events=[
                        {
                            "event_type": EVENT,
                            "source_id": "mail:m1",
                            "correlation_id": "mail:m1",
                            "summary": f"Mail from {self.sender}",
                            "payload": self.payload,
                        }
                    ],
                    connection_poll={"connection_id": "conn-1", "config_generation": 1},
                )
            )

    def record(self, event_id: str, **values: Any) -> str:
        """One ledger event; returns its stored id."""
        stored_id = f"{self.project_id}:{event_id}"
        fields: dict[str, Any] = {
            "event_type": EVENT,
            "aggregate_type": "project",
            "payload": self.payload,
        }
        with PlatformInboundPollingStore.dedicated(self.dsn) as store:
            store.record_domain_event(
                event_id=stored_id,
                account_id=DEFAULT_ACCOUNT_ID,
                project_id=self.project_id,
                aggregate_id=self.project_id,
                **{**fields, **values},
            )
        return stored_id

    def dispatch(self, stored_id: str, status: str) -> None:
        with PlatformInboundPollingStore.dedicated(self.dsn) as store:
            store.record_event_dispatch(
                event_id=stored_id,
                target_type="notification_route",
                target_id="team-chat",
                account_id=DEFAULT_ACCOUNT_ID,
                project_id=self.project_id,
                status=status,
            )

    def age(self, days: int = 40) -> None:
        """Move everything stored so far into the past."""
        past = "now() - (%s * interval '1 day')"
        self.sql(
            f"UPDATE domain_event_ledger SET created_at = {past}, occurred_at = {past}, "
            f"last_dispatch_at = CASE WHEN last_dispatch_at IS NOT NULL THEN {past} END "
            "WHERE project_id = %s",
            (days, days, days, self.project_id),
        )
        self.sql(
            f"UPDATE provider_event_inbox SET received_at = {past} WHERE project_id = %s",
            (days, self.project_id),
        )
        self.sql(
            f"UPDATE notification_delivery_logs SET created_at = {past} WHERE project_id = %s",
            (days, self.project_id),
        )
        self.sql(
            f"UPDATE extension_invocation_logs SET created_at = {past} WHERE bundle_id = %s",
            (days, self.bundle_id),
        )

    def ledger(self) -> set[str]:
        return {
            row[0].removeprefix(f"{self.project_id}:")
            for row in self.sql(
                "SELECT event_id FROM domain_event_ledger WHERE project_id = %s",
                (self.project_id,),
            )
        }

    def tables_naming_the_sender(self) -> set[str]:
        """Every table of the database with the sender anywhere in a row."""
        tables = self.sql("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {
            table
            for (table,) in tables
            if self.sql(
                sql.SQL("SELECT 1 FROM {} AS t WHERE t::text LIKE %s LIMIT 1").format(
                    sql.Identifier(table)
                ),
                (f"%{self.sender}%",),
            )
        }

    def clean(
        self, *, account_id: str = DEFAULT_ACCOUNT_ID, dry_run: bool = False
    ) -> dict[str, int]:
        policy = retention_cleanup.AccountRetentionPolicy(
            account_id=account_id,
            job_logs_days=DAYS,
            action_logs_days=3650,
            trash_days=3650,
            terminal_job_checkpoints_days=3650,
        )
        with psycopg.connect(self.dsn) as conn:
            return retention_cleanup._cleanup_provider_events(
                conn, cache={}, policies=[policy], dry_run=dry_run
            )


@pytest.fixture
def mailbox(disposable_db, monkeypatch):
    from core.infrastructure.db import db_pool

    monkeypatch.setattr(db_pool, "_runtime_env", {"FS_DB_POOL_ENABLED": "0"})
    world = Mailbox(disposable_db.dsn)
    monkeypatch.setattr(notifications, "_deliver_via_provider_runtime", world.deliver)
    yield world
    world.sql("DELETE FROM command_audit_log WHERE command_id = %s", (world.project_id,))
    world.sql("DELETE FROM domain_event_outbox WHERE project_id = %s", (world.project_id,))
    world.sql("DELETE FROM domain_event_ledger WHERE project_id = %s", (world.project_id,))
    world.sql("DELETE FROM extension_bundles WHERE id = %s", (world.bundle_id,))
    world.sql("DELETE FROM projects WHERE id = %s", (world.project_id,))


@pytest.mark.parametrize("attempt_recorded", [True, False])
def test_no_copy_of_an_old_mail_remains_and_its_replay_sends_nothing(
    mailbox, monkeypatch, attempt_recorded
) -> None:
    if not attempt_recorded:
        # The attempt of a sent message could not be stored: its dispatch stays 'matched'.
        def fail(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("attempt not stored")

        monkeypatch.setattr(PlatformInboundPollingStore, "record_event_delivery_attempt", fail)
    mailbox.poll()
    copies = {
        "provider_event_inbox",
        "domain_event_ledger",
        "notification_delivery_logs",
        "extension_invocation_logs",
    }
    if attempt_recorded:
        copies.add("event_delivery_attempts")
    assert mailbox.sql(
        "SELECT status FROM event_dispatches WHERE project_id = %s", (mailbox.project_id,)
    ) == [("succeeded" if attempt_recorded else "matched",)]
    assert mailbox.tables_naming_the_sender() == copies
    [event_id] = mailbox.sent

    # Recent, and another account's pass: nothing goes.
    assert mailbox.clean() == NOTHING
    mailbox.age()
    assert mailbox.clean(account_id=str(uuid4())) == NOTHING
    # A dry run counts the delivery log only once its event is gone.
    assert mailbox.clean(dry_run=True) == {
        "provider_events": 1,
        "ledger_events": 1,
        "notification_logs": 0,
        "invocation_contents": 1,
    }
    assert mailbox.tables_naming_the_sender() == copies

    assert mailbox.clean() == dict.fromkeys(NOTHING, 1)
    assert mailbox.tables_naming_the_sender() == set()
    assert mailbox.clean() == NOTHING
    # The audit entry of the extension call stays, without the content.
    assert mailbox.sql(
        "SELECT invocation_type, status, request_context_jsonb ->> 'event_id' "
        "FROM extension_invocation_logs WHERE bundle_id = %s",
        (mailbox.bundle_id,),
    ) == [("notification_provider_deliver", "ok", event_id)]

    mailbox.poll()
    assert mailbox.sent == [event_id]
    assert mailbox.ledger() == set()
    assert mailbox.tables_naming_the_sender() == set()


def test_finished_events_go_while_pending_referenced_and_audit_records_stay(mailbox) -> None:
    for status in ("matched", "succeeded", "skipped", "failed", "dead_lettered"):
        mailbox.dispatch(mailbox.record(f"finished-{status}"), status)
    mailbox.record("finished-no-route", status="dispatching")

    for status in ("queued", "dispatching"):
        mailbox.dispatch(mailbox.record(f"kept-{status}"), status)
    retrying = mailbox.record("kept-retrying")
    mailbox.dispatch(retrying, "failed")
    mailbox.sql(
        "UPDATE event_dispatches SET next_attempt_at = now() WHERE event_id = %s", (retrying,)
    )
    log_pending = mailbox.record("kept-log-pending")
    mailbox.dispatch(log_pending, "failed")
    mailbox.sql(
        "INSERT INTO notification_delivery_logs (project_id, event_type, status, request_jsonb) "
        "VALUES (%s, %s, 'pending', %s)",
        (mailbox.project_id, EVENT, json.dumps({"event": {"event_id": log_pending}})),
    )
    mailbox.sql(
        "INSERT INTO domain_event_outbox (event_id, event_type, project_id) VALUES (%s, %s, %s)",
        (mailbox.record("kept-outbox"), EVENT, mailbox.project_id),
    )
    start_pending = {**mailbox.payload, "message_id": "m2"}
    mailbox.record("kept-start-pending", payload=start_pending)
    with PlatformInboundPollingStore.dedicated(mailbox.dsn) as store:
        assert delivery.record_provider_event(
            store,
            project_id=mailbox.project_id,
            provider_key=PROVIDER,
            source_id="mail:m2",
            event_type=EVENT,
            payload=start_pending,
            triggers=[{"workflow_id": "wf-1", "trigger_id": "t-1"}],
        ).new
    [(job_id,)] = mailbox.sql(
        "INSERT INTO jobs (project_id, task_id) VALUES (%s, 'ledger-retention') RETURNING id::text",
        (mailbox.project_id,),
    )
    mailbox.record("kept-job", job_id=job_id)
    mailbox.record("kept-redrive-audit", event_type="event.redrive.requested")
    for kind in ("duplicate", "rejected"):
        mailbox.record(f"kept-{kind}-audit", event_type=f"workflow.ingress.{kind}")
    mailbox.record("kept-extension", aggregate_type="extension")
    mailbox.sql(
        "INSERT INTO command_audit_log (command_id, command_type, account_id, actor_type, "
        "actor_id, event_id) VALUES (%s, 'start_workflow', %s, 'user', 'u-1', %s)",
        (mailbox.project_id, DEFAULT_ACCOUNT_ID, mailbox.record("kept-command-audit")),
    )
    mailbox.age()
    mailbox.record("kept-recent")
    # An old event that was delivered again yesterday.
    mailbox.dispatch(mailbox.record("kept-redelivered"), "succeeded")
    mailbox.sql(
        "UPDATE domain_event_ledger SET created_at = now() - interval '40 days', "
        "occurred_at = now() - interval '40 days' WHERE event_id = %s",
        (f"{mailbox.project_id}:kept-redelivered",),
    )
    everything = mailbox.ledger()
    kept = {item for item in everything if item.startswith("kept-")}
    assert len(everything) == 20

    assert mailbox.clean() == {**NOTHING, "ledger_events": 6}
    assert mailbox.ledger() == kept

    # The job's pages read its events; once the job is deleted, they go too.
    mailbox.sql("DELETE FROM jobs WHERE id = %s", (job_id,))
    assert mailbox.clean() == {**NOTHING, "ledger_events": 1}
    assert mailbox.ledger() == kept - {"kept-job"}
