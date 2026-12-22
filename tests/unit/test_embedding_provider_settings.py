"""Settings -> Chat Models -> Semantic search: choosing the provider that builds vectors."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.application.knowledge_base import provider_renewal
from core.application.knowledge_base.semantic import SemanticIndex, SemanticState
from core.application.management.command_services_model_provider import ModelProviderCommandService
from core.application.management.errors import (
    ServiceError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.management.scope import ScopeContext
from core.application.orchestration import model_provider as model_provider_runtime
from core.application.settings import embedding_credentials, embedding_repository
from core.infrastructure.db import (
    action_log_store,
    db_pool,
    model_provider_store,
    workflow_knowledge_store_sync,
)
from core.infrastructure.db.workflow_knowledge_store_common import (
    PostgresAgeWorkflowKnowledgeStoreBase,
)
from core.infrastructure.runtime import embedding_cache

SCOPE = ScopeContext(account_id="acc-1", actor_id="owner")
OPENAI = {
    "provider_type": "openai",
    "_decrypted_api_key": "test-key",  # pragma: allowlist secret - test literal
}


@pytest.fixture
def world(monkeypatch):
    """One account with stored settings, a provider and an embedding endpoint, all fake."""
    state = SimpleNamespace(
        stored={},
        provider=dict(OPENAI),
        probe=MagicMock(return_value=1536),
        cleared=[],
        retried=[],
        limit=(True, 0),
        log_action=MagicMock(),
    )

    def read(*, conn, setting_key, account_id):
        assert setting_key == "embedding_settings"
        value = state.stored.get(account_id)
        return None if value is None else {"account_id": account_id, "setting_value_jsonb": value}

    def save(*, conn, account_id, setting_key, value, updated_by):
        assert setting_key == "embedding_settings"
        assert updated_by == "owner"
        state.stored[account_id] = value

    def resolve(provider_id, *, account_id):
        assert account_id == "acc-1"
        if state.provider is None:
            raise model_provider_runtime.ModelProviderResolutionError("not found")
        return state.provider

    @contextmanager
    def transaction(conn):
        yield conn

    monkeypatch.setattr(embedding_repository, "get_system_setting", read)
    monkeypatch.setattr(embedding_repository, "save_system_setting", save)
    monkeypatch.setattr(model_provider_runtime, "_resolve_named_provider", resolve)
    monkeypatch.setattr(embedding_cache, "probe_openai_embedding", state.probe)
    monkeypatch.setattr(db_pool, "transaction_connection", transaction)
    monkeypatch.setattr(
        workflow_knowledge_store_sync,
        "clear_account_sync_digests",
        lambda conn, *, account_id: state.cleared.append(account_id),
    )
    monkeypatch.setattr(
        provider_renewal,
        "retry_failed_passages",
        lambda conn, *, account_id: state.retried.append(account_id),
    )
    monkeypatch.setattr(
        "core.application.management.command_services_model_provider."
        "consume_model_provider_verification_limit",
        lambda conn, **_: state.limit,
    )
    monkeypatch.setattr(
        model_provider_store,
        "list_enabled_model_providers",
        lambda conn, *, account_id, routable_only: [
            {"id": "p-openai", "name": "Company OpenAI", "provider_type": "openai"},
            {"id": "p-claude", "name": "Claude", "provider_type": "anthropic"},
        ],
    )
    monkeypatch.setattr(action_log_store, "log_action", state.log_action)
    # As in production: the store behind this service offers a connection, no log_action.
    state.service = ModelProviderCommandService(lambda: SimpleNamespace(conn=object()))
    return state


def test_fresh_account_is_off_and_offers_only_openai_providers(world):
    assert world.service.get_embedding_settings(scope=SCOPE) == {
        "provider_id": "",
        "status": "off",
        "model": "text-embedding-3-small",
        "providers": [{"id": "p-openai", "name": "Company OpenAI"}],
    }


def test_selection_is_what_both_embedding_consumers_resolve(world):
    view = world.service.select_embedding_provider("p-openai", scope=SCOPE)

    assert (view["provider_id"], view["status"]) == ("p-openai", "ready")
    assert (
        embedding_credentials.resolve_embedding_openai_api_key(account_id="acc-1", conn=object())
        == "test-key"
    )
    world.probe.assert_called_once_with("test-key", "text-embedding-3-small")


def test_selection_makes_both_indexes_rebuild_and_is_audited(world):
    world.service.select_embedding_provider("p-openai", scope=SCOPE)

    assert world.cleared == world.retried == ["acc-1"]
    logged = world.log_action.call_args.kwargs
    assert logged["action_type"] == "embedding_provider_changed"
    assert logged["result"] == {"previous": None, "selected": "custom:p-openai"}
    assert "test-key" not in str(logged)


def test_the_knowledge_base_uses_the_selected_provider(world, monkeypatch):
    """Indexing and questions both send the chosen key, and stop when it is turned off."""
    clients = []

    def client(**options):
        clients.append(options)
        vector = SimpleNamespace(embedding=[0.0] * embedding_repository.EMBEDDING_DIMENSIONS)
        create = MagicMock(return_value=SimpleNamespace(data=[vector]))
        return SimpleNamespace(embeddings=SimpleNamespace(create=create))

    monkeypatch.setattr("openai.OpenAI", client)
    index = SemanticIndex(lambda: SimpleNamespace(conn=object()))
    assert index.embedder("acc-1") is None
    assert index.query("acc-1", "a dog?").state is SemanticState.OFF

    world.service.select_embedding_provider("p-openai", scope=SCOPE)
    index.embedder("acc-1")(["Pets"])
    assert index.query("acc-1", "a dog?").state is SemanticState.ON
    assert [options["api_key"] for options in clients] == ["test-key"] * 2

    world.service.select_embedding_provider("", scope=SCOPE)
    assert index.query("acc-1", "a dog?").state is SemanticState.OFF


def test_a_key_rejected_later_leaves_the_question_to_word_search(world, monkeypatch):
    world.stored["acc-1"] = {"provider": "custom:p-openai"}
    monkeypatch.setattr("openai.OpenAI", MagicMock(side_effect=RuntimeError("401")))
    index = SemanticIndex(lambda: SimpleNamespace(conn=object()))

    answer = index.query("acc-1", "a question asked after the key was revoked")

    assert (answer.state, answer.vector) == (SemanticState.UNAVAILABLE, None)


def test_the_workflow_index_builds_the_same_vectors_by_default(monkeypatch):
    monkeypatch.delenv("FS_WORKFLOW_KNOWLEDGE_EMBED_MODEL", raising=False)
    assert (
        PostgresAgeWorkflowKnowledgeStoreBase._embedding_model()
        == embedding_repository.EMBEDDING_MODEL
    )


def test_turning_off_needs_no_working_provider(world):
    world.stored["acc-1"] = {"provider": "custom:p-openai"}
    world.provider = None

    view = world.service.select_embedding_provider("", scope=SCOPE)

    assert view["status"] == "off"
    assert world.cleared == []
    world.probe.assert_not_called()


@pytest.mark.parametrize("verified, cleared", [("p-openai", ["acc-1"]), ("p-other", [])])
def test_verifying_the_selected_provider_again_rebuilds_the_index(world, verified, cleared):
    world.stored["acc-1"] = {"provider": "custom:p-openai"}

    world.service._refresh_embeddings_of(conn=object(), account_id="acc-1", provider_id=verified)

    assert world.cleared == world.retried == cleared


def test_a_selected_provider_that_stops_resolving_is_reported(world):
    world.stored["acc-1"] = {"provider": "custom:p-openai"}
    world.provider = None

    view = world.service.get_embedding_settings(scope=SCOPE)

    assert (view["provider_id"], view["status"]) == ("p-openai", "unavailable")


@pytest.mark.parametrize(
    "provider, error",
    [
        (None, ServiceNotFoundError),
        ({**OPENAI, "provider_type": "anthropic"}, ServiceValidationError),
        ({"provider_type": "openai"}, ServiceValidationError),
    ],
)
def test_a_provider_that_cannot_embed_is_refused_and_nothing_changes(world, provider, error):
    world.stored["acc-1"] = {"provider": "custom:p-old"}
    world.provider = provider

    with pytest.raises(error):
        world.service.select_embedding_provider("p-new", scope=SCOPE)

    assert world.stored["acc-1"] == {"provider": "custom:p-old"}
    assert world.cleared == []


@pytest.mark.parametrize(
    "probe, code",
    [
        ({"side_effect": RuntimeError("401 invalid api key sk-secret")}, "authentication_error"),
        ({"return_value": 8}, "invalid_response"),
    ],
)
def test_a_failed_probe_is_refused_without_leaking_the_upstream_text(world, probe, code):
    world.probe.configure_mock(**probe)

    with pytest.raises(ServiceError) as caught:
        world.service.select_embedding_provider("p-openai", scope=SCOPE)

    assert caught.value.status_code == 422
    assert caught.value.payload["code"] == code
    assert "sk-secret" not in str(caught.value.payload)
    assert world.stored == {}


def test_probing_is_rate_limited(world):
    world.limit = (False, 30)

    with pytest.raises(ServiceError) as caught:
        world.service.select_embedding_provider("p-openai", scope=SCOPE)

    assert caught.value.status_code == 429
    world.probe.assert_not_called()


def test_clearing_digests_touches_only_the_sync_marker_of_one_account():
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor

    # The fixture replaces this function; this test does not use the fixture.
    workflow_knowledge_store_sync.clear_account_sync_digests(conn, account_id="acc-1")

    sql, params = cursor.execute.call_args.args
    assert sql.split()[:3] == ["DELETE", "FROM", "public.platform_workflow_knowledge_documents"]
    assert params == ("acc-1", "__catalog_sync_digest__", "sync_state")
