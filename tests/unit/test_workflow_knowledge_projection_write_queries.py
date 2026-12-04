from __future__ import annotations

import re

from core.infrastructure.db import workflow_knowledge_store_projection as projection_write

# An AGE property-map pattern such as (a:Entity {id: row.id}) compiles to an
# agtype containment filter that no idx_entity_* index serves; with UNWIND it
# turns every batch into a nested loop over the whole Entity label.
_PROPERTY_MAP_LOOKUP = re.compile(r"\(\s*\w+\s*:\s*Entity\s*\{")


def test_edge_write_finds_endpoints_through_indexed_equality() -> None:
    query = projection_write._CREATE_GRAPH_EDGES

    assert "MERGE" not in query
    assert not _PROPERTY_MAP_LOOKUP.search(query)
    for alias, key in (("a", "source_id"), ("b", "target_id")):
        assert f"WHERE {alias}.id = row.{key}" in query
        assert f"AND {alias}.project_scope = row.project_scope" in query


def test_node_write_inserts_without_merge_lookup() -> None:
    query = projection_write._CREATE_GRAPH_NODES

    assert "MERGE" not in query
    assert "MATCH" not in query
    assert "CREATE (n:Entity" in query


def test_unique_rows_keeps_last_row_per_key() -> None:
    rows = [
        {"edge_id": "e1", "kind": "old"},
        {"edge_id": "e2", "kind": "only"},
        {"edge_id": "e1", "kind": "new"},
    ]

    assert projection_write._unique_rows(rows, "edge_id") == [
        {"edge_id": "e1", "kind": "new"},
        {"edge_id": "e2", "kind": "only"},
    ]
