"""Retention of finished provider events, measured on the canonical PostgreSQL schema.

The stored payload of an event can hold personal data (a mail's sender and
subject), so a finished event goes with the job-log window. A pending start keeps
its event, and an event the provider sends again after that starts nothing.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.tooling.ops import retention_cleanup, retention_event_repository
from core.application.workflows import provider_event_delivery as delivery

pytestmark = pytest.mark.integration

PROVIDER = "fixture.mail"
EVENT = "fixture.mail.received"
DAYS = 30


class Events:
    """The provider events of one project."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.project_id = str(uuid4())
        self.sql(
            "INSERT INTO projects (id, name, account_id) VALUES (%s, %s, %s)",
            (self.project_id, f"Event retention {self.project_id}", DEFAULT_ACCOUNT_ID),
        )

    def sql(self, query: str, params: tuple = ()) -> list[tuple]:
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            cur = conn.execute(query, params)
            return list(cur.fetchall()) if cur.description else []

    def record(self, source_id: str, workflows: tuple[str, ...] = ("wf-1",)):
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            return delivery.record_provider_event(
                SimpleNamespace(conn=conn),
                project_id=self.project_id,
                provider_key=PROVIDER,
                source_id=source_id,
                event_type=EVENT,
                payload={"from": "customer@example.com", "subject": "Order"},
                triggers=[{"workflow_id": item, "trigger_id": f"t-{item}"} for item in workflows],
            )

    def add(self, source_id: str, *, received: int, starts: dict[str, tuple[str, int]]) -> None:
        """An event received ``received`` days ago; starts map workflow to (status, age)."""
        assert self.record(source_id, tuple(starts)).new
        self.sql(
            "UPDATE provider_event_inbox SET received_at = now() - (%s * interval '1 day') "
            "WHERE project_id = %s AND source_id = %s",
            (received, self.project_id, source_id),
        )
        for workflow_id, (status, age) in starts.items():
            self.sql(
                "UPDATE provider_event_dispatches SET status = %s, "
                "updated_at = now() - (%s * interval '1 day') WHERE delivery_key = %s",
                (
                    status,
                    age,
                    delivery.provider_trigger_delivery_key(
                        self.project_id,
                        workflow_id,
                        delivery.provider_trigger_task_id(PROVIDER, source_id),
                    ),
                ),
            )

    def stored(self) -> set[str]:
        return {
            row[0]
            for row in self.sql(
                "SELECT source_id FROM provider_event_inbox WHERE project_id = %s",
                (self.project_id,),
            )
        }

    def starts(self) -> int:
        [(count,)] = self.sql(
            "SELECT count(*) FROM provider_event_dispatches WHERE project_id = %s",
            (self.project_id,),
        )
        return int(count)

    def clean(self, *, days: int = DAYS, dry_run: bool = False) -> int:
        policy = retention_cleanup.AccountRetentionPolicy(
            account_id=DEFAULT_ACCOUNT_ID,
            job_logs_days=days,
            action_logs_days=3650,
            trash_days=3650,
            terminal_job_checkpoints_days=3650,
        )
        with psycopg.connect(self.dsn) as conn:
            return retention_cleanup._cleanup_provider_events(
                conn, cache={}, policies=[policy], dry_run=dry_run
            )["provider_events"]


@pytest.fixture
def events(disposable_db):
    world = Events(disposable_db.dsn)
    yield world
    world.sql("DELETE FROM projects WHERE id = %s", (world.project_id,))


def test_old_finished_events_go_while_pending_and_recent_ones_stay(events) -> None:
    events.add("accepted", received=40, starts={"wf-1": ("accepted", 40)})
    events.add("failed", received=40, starts={"wf-1": ("failed", 35)})
    events.add("unbound", received=40, starts={})
    events.add("pending", received=400, starts={"wf-1": ("pending", 400)})
    events.add(
        "half-pending", received=40, starts={"wf-1": ("accepted", 40), "wf-2": ("pending", 40)}
    )
    events.add("just-failed", received=40, starts={"wf-1": ("failed", 1)})
    events.add("recent", received=29, starts={"wf-1": ("accepted", 29)})
    kept = {"pending", "half-pending", "just-failed", "recent"}

    assert events.clean(dry_run=True) == 3
    assert len(events.stored()) == 7

    assert events.clean() == 3
    assert events.stored() == kept
    assert events.starts() == 5
    assert events.clean() == 0


@pytest.mark.parametrize("starts", [{"wf-1": ("accepted", 40)}, {"wf-1": ("failed", 40)}, {}])
def test_a_removed_event_sent_again_starts_nothing(events, starts) -> None:
    events.add("m1", received=40, starts=starts)
    assert events.clean() == 1

    # Another workflow bound since then does not start on the old event either.
    replay = events.record("m1", ("wf-1", "wf-2"))

    assert replay == delivery.RecordedEvent(new=False)
    assert events.stored() == set()
    assert events.starts() == 0
    assert events.record("m2").new
    # The marker names the event and nothing the provider said about it.
    [(marker,)] = events.sql(
        "SELECT row_to_json(d)::text FROM provider_webhook_deliveries AS d WHERE delivery_key = %s",
        (delivery.provider_event_marker_key(events.project_id, PROVIDER, "m1"),),
    )
    assert "customer@example.com" not in marker


def test_every_batch_is_removed_in_its_own_transaction(events, monkeypatch) -> None:
    for index in range(5):
        events.add(f"m{index}", received=40, starts={"wf-1": ("accepted", 40)})
    batches: list[int] = []

    def _two_at_a_time(cur, **kwargs):
        # Committed by the loop: another connection already misses earlier batches.
        assert len(events.stored()) == 5 - sum(batches)
        batches.append(
            retention_event_repository._delete_or_count_finished_provider_events(
                cur, **kwargs, limit=2
            )
        )
        return batches[-1]

    monkeypatch.setattr(retention_cleanup, "PROVIDER_EVENT_BATCH_SIZE", 2)
    monkeypatch.setattr(
        retention_cleanup, "_delete_or_count_finished_provider_events", _two_at_a_time
    )

    assert events.clean() == 5
    assert batches == [2, 2, 1]


def test_a_replay_during_the_deletion_waits_and_starts_nothing(events) -> None:
    events.add("m1", received=40, starts={"wf-1": ("failed", 40)})
    replays: list[delivery.RecordedEvent] = []
    with psycopg.connect(events.dsn) as conn, conn.cursor() as cur:
        removed = retention_event_repository._delete_or_count_finished_provider_events(
            cur, cache={}, account_id=DEFAULT_ACCOUNT_ID, days=DAYS, dry_run=False
        )
        assert removed == 1
        thread = threading.Thread(target=lambda: replays.append(events.record("m1")), daemon=True)
        thread.start()
        thread.join(1)
        assert thread.is_alive(), "the replay did not wait for the deletion"
        conn.commit()
    thread.join(15)

    assert replays == [delivery.RecordedEvent(new=False)]
    assert events.stored() == set()
