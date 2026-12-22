"""Worker loop that indexes published knowledge in the background (ADR 0086 §10)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("platform.worker.knowledge_indexing")

INTERVAL_SECONDS = 5.0
RENEWAL_INTERVAL_SECONDS = 3600.0


def _sync_graphs(get_logger: Callable[[], Any]) -> None:
    from core.infrastructure.db.db_pool import transaction_connection
    from core.infrastructure.db.knowledge_graph_store import sync_account

    with get_logger().conn.cursor() as cur:
        cur.execute("SELECT DISTINCT account_id::text FROM knowledge_bases")
        accounts = [str(row[0]) for row in cur.fetchall()]
    for account_id in accounts:
        with transaction_connection(get_logger()) as conn:
            sync_account(conn, account_id)


def _run(step: str, action: Callable[[], object]) -> object:
    try:
        return action()
    except Exception as exc:
        # The cause may quote a card, so only its kind is logged.
        logger.warning("Knowledge indexing: %s failed: %s", step, type(exc).__name__)
        return None


def start_knowledge_indexing_loop(
    *, interval_seconds: float = INTERVAL_SECONDS
) -> tuple[threading.Event, threading.Thread] | None:
    from core.application.knowledge_base.postgres import postgres_session
    from core.application.knowledge_base.provider_renewal import renew_embedding_checks
    from core.application.knowledge_base.semantic import SemanticIndex, index_pending
    from core.application.management.command_services_model_provider import (
        ModelProviderCommandService,
    )
    from core.infrastructure.db.platform_logger_common import resolve_observability_dsn
    from core.infrastructure.db.platform_stores import PlatformWorkerStore

    dsn = resolve_observability_dsn()
    if not dsn:
        logger.info("Knowledge indexing loop skipped: no database DSN configured")
        return None

    def store() -> Any:
        return PlatformWorkerStore.get_shared_instance(dsn)

    session, semantic = postgres_session(store), SemanticIndex(store)
    providers = ModelProviderCommandService(store)
    stop_event = threading.Event()

    def _loop() -> None:
        next_renewal = 0.0
        while not stop_event.is_set():
            _run("the graph", lambda: _sync_graphs(store))
            if time.monotonic() >= next_renewal:
                next_renewal = time.monotonic() + RENEWAL_INTERVAL_SECONDS
                _run(
                    "the provider check",
                    lambda: renew_embedding_checks(
                        store,
                        semantic.embedder,
                        lambda provider_id, scope: providers.reverify_model_provider(
                            provider_id, scope=scope
                        ),
                    ),
                )
            # A full batch means more is waiting, so go on without a pause.
            if not _run("vectors", lambda: index_pending(session, semantic.embedder)):
                stop_event.wait(max(1.0, float(interval_seconds)))

    thread = threading.Thread(target=_loop, name="knowledge-indexing", daemon=True)
    thread.start()
    return stop_event, thread


__all__ = ["start_knowledge_indexing_loop"]
