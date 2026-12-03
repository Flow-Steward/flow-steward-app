from __future__ import annotations

import pytest

from core.application.tooling.db.upgrade_db import upgrade_database
from core.application.workflows.knowledge_projection_models import (
    WorkflowKnowledgeEdge,
    WorkflowKnowledgeNode,
    WorkflowKnowledgeProjection,
)
from core.infrastructure.db.workflow_knowledge_store import (
    PostgresAgeWorkflowKnowledgeStore,
)
from tests import _disposable_db

_ACCOUNT_ID = "00000000-0000-0000-0000-000000000002"
_PROJECT_A = "11111111-1111-1111-1111-111111111111"
_PROJECT_B = "22222222-2222-2222-2222-222222222222"


def _projection(workflow_id: str, *, steps: int) -> WorkflowKnowledgeProjection:
    workflow_node = f"workflow:{workflow_id}"
    nodes = [WorkflowKnowledgeNode(id=workflow_node, kind="workflow", label=workflow_id)]
    edges = []
    for index in range(steps):
        step_node = f"step:{workflow_id}:{index}"
        nodes.append(
            WorkflowKnowledgeNode(
                id=step_node,
                kind="step",
                label=f"Step {index}",
                metadata={"workflow_id": workflow_id},
            )
        )
        edges.append(
            WorkflowKnowledgeEdge(
                id=f"contains_step:{workflow_id}:{index}",
                kind="contains_step",
                source_id=workflow_node,
                target_id=step_node,
            )
        )
    # A repeated edge must still be written once, as the former MERGE did.
    edges.append(edges[0])
    return WorkflowKnowledgeProjection(nodes=nodes, edges=edges)


def _scope_graph(
    store: PostgresAgeWorkflowKnowledgeStore, project_scope: str
) -> tuple[list[str], list[tuple[str, str, str]]]:
    params = {"account_id": _ACCOUNT_ID, "project_scope": project_scope}
    nodes = store._run_cypher(
        """
        MATCH (n:Entity)
        WHERE n.account_id = $account_id AND n.project_scope = $project_scope
        RETURN n.id AS id
        """,
        columns=["id"],
        params=params,
    )
    edges = store._run_cypher(
        """
        MATCH (a:Entity)-[r:RELATES_TO]->(b:Entity)
        WHERE r.account_id = $account_id AND r.project_scope = $project_scope
        RETURN r.edge_id AS edge_id, a.project_scope AS source_scope, b.project_scope AS target_scope
        """,
        columns=["edge_id", "source_scope", "target_scope"],
        params=params,
    )
    return (
        sorted(row["id"] for row in nodes),
        sorted((row["edge_id"], row["source_scope"], row["target_scope"]) for row in edges),
    )


@pytest.mark.integration
def test_projection_rewrite_replaces_scope_graph_without_crossing_scopes() -> None:
    """Rebuilding a scope must replace its graph exactly and leave other scopes intact."""

    reason = _disposable_db.unavailable_reason()
    if reason:
        pytest.skip(f"disposable canonical PostgreSQL unavailable: {reason}")

    database = _disposable_db.start_disposable_db()
    try:
        with _disposable_db.redirected_to(database):
            upgrade_database(
                dsn=database.dsn,
                author="workflow-knowledge-projection-write-test",
                maintenance_confirmed=True,
            )
            store = PostgresAgeWorkflowKnowledgeStore(dsn=database.dsn)

            # Both scopes hold the same entity ids, as project scopes do for
            # account-wide workflows.
            for project_id in (_PROJECT_A, _PROJECT_B):
                store.upsert_projection(
                    projection=_projection("shared", steps=3),
                    account_id=_ACCOUNT_ID,
                    project_id=project_id,
                )
            store.upsert_projection(
                projection=_projection("shared", steps=2),
                account_id=_ACCOUNT_ID,
                project_id=_PROJECT_A,
            )

            nodes_a, edges_a = _scope_graph(store, _PROJECT_A)
            nodes_b, edges_b = _scope_graph(store, _PROJECT_B)
    finally:
        _disposable_db.stop_disposable_db(database.container)

    assert nodes_a == ["step:shared:0", "step:shared:1", "workflow:shared"]
    assert edges_a == [
        ("contains_step:shared:0", _PROJECT_A, _PROJECT_A),
        ("contains_step:shared:1", _PROJECT_A, _PROJECT_A),
    ]
    assert nodes_b == [
        "step:shared:0",
        "step:shared:1",
        "step:shared:2",
        "workflow:shared",
    ]
    assert edges_b == [
        ("contains_step:shared:0", _PROJECT_B, _PROJECT_B),
        ("contains_step:shared:1", _PROJECT_B, _PROJECT_B),
        ("contains_step:shared:2", _PROJECT_B, _PROJECT_B),
    ]
