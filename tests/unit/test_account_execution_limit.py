import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.application.jobs.account_execution_limit import account_execution_limit_for
from core.application.settings.platform_contracts import CoreEntitlementService
from core.infrastructure.runtime.worker import queue


def test_required_owner_fails_closed_without_matching_registered_source():
    entitlements = CoreEntitlementService()
    assert account_execution_limit_for(entitlements) is None
    missing_owner = account_execution_limit_for(entitlements, required_source="test.required")
    assert missing_owner is not None
    assert missing_owner("account") == 0

    source = Mock()
    source.limits_for.side_effect = lambda account: {
        "allowed": {"concurrent_runs": 2},
        "suspended": {"concurrent_runs": 0},
    }.get(account, {})
    with entitlements.platform_module_scope("test.required", {"entitlement_source"}):
        entitlements.register_entitlement_source(source)
    entitlements.seal()

    assert missing_owner("allowed") == 2
    assert missing_owner("suspended") == 0
    assert missing_owner("unassigned") == 0
    optional = account_execution_limit_for(entitlements)
    assert optional is not None
    assert optional("unassigned") is None
    wrong_owner = account_execution_limit_for(entitlements, required_source="test.other")
    assert wrong_owner is not None
    assert wrong_owner("allowed") == 0
    source.limits_for.side_effect = RuntimeError("source unavailable")
    assert missing_owner("allowed") == 0


@pytest.mark.parametrize("resume", [False, True])
def test_capped_project_lease_dispatches_only_one_delivery(resume):
    channel = Mock()
    method = SimpleNamespace(delivery_tag="delivery")
    body = b'{"job_id":"11","message_type":"workflow_resume"}' if resume else b'{"job_id":"11"}'
    channel.basic_get.return_value = (method, None, body)
    callback = Mock(return_value="ack")
    lease_store = Mock()
    lease_store.heartbeat.return_value = {"project_id": "project"}
    lease_store.active_job_is_terminal.return_value = False

    assert queue._drain_project_queue(
        channel,
        project_id="project",
        callback=callback,
        worker_id="worker",
        lease_store=lease_store,
        lease={"account_execution_capped": True},
    ) == (1, False)

    channel.basic_get.assert_called_once()
    channel.basic_ack.assert_called_once_with(delivery_tag="delivery")
    callback.assert_called_once()
    assert callback.call_args.args[0]["job_id"] == "11"


def test_capped_project_lease_requeues_when_confirmation_fails():
    channel = Mock()
    method = SimpleNamespace(delivery_tag="delivery")
    channel.basic_get.return_value = (method, None, b'{"job_id":"11"}')
    callback = Mock()
    lease_store = Mock()
    lease_store.heartbeat.return_value = None

    assert queue._drain_project_queue(
        channel,
        project_id="project",
        callback=callback,
        worker_id="worker",
        lease_store=lease_store,
        lease={"account_execution_capped": True},
    ) == (0, True)

    callback.assert_not_called()
    channel.basic_nack.assert_called_once_with(delivery_tag="delivery", requeue=True)


@pytest.mark.parametrize("publish_fails", [False, True])
def test_capped_ready_hint_rotates_before_ack_or_requeues_on_publish_failure(
    monkeypatch, publish_fails
):
    consumer, publisher, connection = Mock(), Mock(), Mock()
    connection.channel.side_effect = [consumer, publisher]
    lease_store = Mock()
    lease_store.acquire.side_effect = lambda project_id: (
        {"project_id": project_id, "account_execution_capped": True}
        if project_id == "other-account"
        else None
    )
    lease_store.project_exists.return_value = True
    lease_store.project_uses_account_execution_limit.return_value = True
    drain = Mock(return_value=(1, False))
    monkeypatch.setattr(queue, "_connect", lambda _url: connection)
    monkeypatch.setattr(queue, "_ProjectLeaseStore", lambda *_args, **_kwargs: lease_store)
    monkeypatch.setattr(queue, "_recover_ready_hints_for_project_backlog", Mock())
    monkeypatch.setattr(queue, "_drain_project_queue", drain)
    monkeypatch.setattr(queue, "_project_queue_depth", lambda *_args: 0)
    monkeypatch.setattr(queue.time, "sleep", lambda _seconds: None)

    events = deque(
        [
            {"project_id": "capped-account", "job_id": "a"},
            {"project_id": "other-account", "job_id": "b"},
        ]
    )
    settlements = []
    consumer.basic_ack.side_effect = lambda **kwargs: settlements.append(kwargs["delivery_tag"])

    def publish(**kwargs):
        publisher.confirm_delivery.assert_called_once()
        assert kwargs["mandatory"]
        assert kwargs["properties"].delivery_mode == 2
        assert settlements == []
        if publish_fails:
            raise RuntimeError("broker did not confirm")
        events.append(json.loads(kwargs["body"]))

    publisher.basic_publish.side_effect = publish

    def consume_once(**_kwargs):
        callback = consumer.basic_consume.call_args.kwargs["on_message_callback"]
        for _ in range(1 if publish_fails else 2):
            hint = events.popleft()
            callback(
                consumer,
                SimpleNamespace(delivery_tag=hint["job_id"]),
                None,
                json.dumps(hint).encode(),
            )
        raise KeyboardInterrupt

    connection.process_data_events.side_effect = consume_once
    queue.consume_ready_projects(
        callback=Mock(),
        account_execution_limit=lambda _account_id: 1,
    )

    if publish_fails:
        consumer.basic_nack.assert_called_once_with(delivery_tag="a", requeue=True)
        consumer.basic_ack.assert_not_called()
        drain.assert_not_called()
    else:
        consumer.basic_nack.assert_not_called()
        assert settlements == ["a", "b"]
        assert drain.call_args.kwargs["project_id"] == "other-account"
        assert events[0]["project_id"] == "capped-account"
