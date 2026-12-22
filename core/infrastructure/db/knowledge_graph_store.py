"""The Apache AGE graph of links between published knowledge cards (ADR 0086 §10).

Relation rows are the source of truth; the graph is built from them in the background
and holds identifiers only. It can be dropped at any time and is built again.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from typing import Any

from psycopg import sql

from core.infrastructure.db.workflow_knowledge_store_common import (
    _bind_cypher_params,
    _cypher_sql_literal,
    _decode_agtype,
)

logger = logging.getLogger(__name__)

GRAPH = "company_knowledge_graph"
_VERTEX_LABELS = ("Card", "Account")
_EDGE_LABEL = "LINKED"
_BATCH = 250
_LOCK = "knowledge-graph"


def _enter(cur: Any) -> None:
    """AGE for this transaction only: the search path is restored when it ends."""
    cur.execute("LOAD 'age'")
    cur.execute('SET LOCAL search_path = ag_catalog, "$user", public')


def _cypher(cur: Any, query: str, column: str, **params: Any) -> list[Any]:
    cur.execute(
        sql.SQL("SELECT * FROM ag_catalog.cypher({graph}, {query}) AS ({column} agtype)").format(
            graph=sql.Literal(GRAPH),
            query=_cypher_sql_literal(_bind_cypher_params(query, params)),
            column=sql.Identifier(column),
        )
    )
    rows = cur.fetchall()
    return [_decode_agtype(row[column] if isinstance(row, dict) else row[0]) for row in rows]


def _graph_exists(cur: Any) -> bool:
    cur.execute("SELECT 1 FROM ag_catalog.ag_graph WHERE name = %s", (GRAPH,))
    return cur.fetchone() is not None


def _ensure_graph(cur: Any) -> None:
    if _graph_exists(cur):
        return
    cur.execute("SELECT ag_catalog.create_graph(%s)", (GRAPH,))
    for label in _VERTEX_LABELS:
        cur.execute("SELECT ag_catalog.create_vlabel(%s, %s)", (GRAPH, label))
    cur.execute("SELECT ag_catalog.create_elabel(%s, %s)", (GRAPH, _EDGE_LABEL))
    for label, key in (("Card", "card_id"), ("Card", "account_id"), ("Account", "account_id")):
        cur.execute(
            sql.SQL(
                "CREATE INDEX ON {table} USING btree "
                "((ag_catalog.agtype_access_operator(properties, {key}::ag_catalog.agtype)))"
            ).format(table=sql.Identifier(GRAPH, label), key=sql.Literal(json.dumps(key)))
        )


def _links(cur: Any, account_id: str) -> list[list[str]]:
    cur.execute(
        """
        SELECT r.source_card_id::text AS source, r.target_card_id::text AS target, r.kind
          FROM public.knowledge_relations r
          JOIN public.knowledge_cards s ON s.id = r.source_card_id
           AND s.published_revision IS NOT NULL
          JOIN public.knowledge_cards t ON t.id = r.target_card_id
           AND t.published_revision IS NOT NULL
         WHERE r.account_id = %s ORDER BY 1, 2, 3
        """,
        (account_id,),
    )
    return [[str(row[0]), str(row[1]), str(row[2])] for row in cur.fetchall()]


def _version(cur: Any, account_id: str) -> str:
    """Changes with every publication of the account: only a publication changes links
    between cards that stay published."""
    cur.execute(
        "SELECT md5(COALESCE(string_agg(b.id::text || ':' || b.snapshot_seq, ',' ORDER BY b.id), "
        "'')) AS version FROM public.knowledge_bases b WHERE b.account_id = %s",
        (account_id,),
    )
    row = cur.fetchone()
    return str(row["version"] if isinstance(row, dict) else row[0])


def _built(cur: Any, account_id: str) -> list[Any]:
    """The digest and the version of the account's graph; empty when there is none."""
    rows = _cypher(
        cur,
        "MATCH (a:Account) WHERE a.account_id = $account_id RETURN [a.digest, a.version]",
        "state",
        account_id=account_id,
    )
    return list(rows[0]) if rows else []


def sync_account(conn: Any, account_id: str) -> bool:
    """Build the account's part of the graph again when its links changed.

    ``conn`` is inside a transaction, so readers see the old graph or the new one.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (_LOCK,))
        # Read before the links: they may then be newer than the version says, never older.
        version = _version(cur, account_id)
        links = _links(cur, account_id)
        digest = hashlib.sha256(json.dumps(links).encode()).hexdigest()
        _enter(cur)
        _ensure_graph(cur)
        built = _built(cur, account_id)
        if built == [digest, version]:
            return False
        if built[:1] == [digest]:
            _cypher(
                cur,
                "MATCH (a:Account) WHERE a.account_id = $account_id SET a.version = $version",
                "same",
                account_id=account_id,
                version=version,
            )
            return False
        for label in _VERTEX_LABELS:
            _cypher(
                cur,
                f"MATCH (n:{label}) WHERE n.account_id = $account_id DETACH DELETE n",
                "gone",
                account_id=account_id,
            )
        cards = sorted({card_id for source, target, _kind in links for card_id in (source, target)})
        for start in range(0, len(cards), _BATCH):
            _cypher(
                cur,
                "UNWIND $cards AS id CREATE (:Card {card_id: id, account_id: $account_id})",
                "made",
                cards=cards[start : start + _BATCH],
                account_id=account_id,
            )
        for start in range(0, len(links), _BATCH):
            _cypher(
                cur,
                """
                UNWIND $links AS link
                MATCH (a:Card), (b:Card)
                WHERE a.card_id = link.source AND b.card_id = link.target
                CREATE (a)-[:LINKED {kind: link.kind}]->(b)
                """,
                "made",
                links=[
                    {"source": source, "target": target, "kind": kind}
                    for source, target, kind in links[start : start + _BATCH]
                ],
            )
        _cypher(
            cur,
            "CREATE (:Account {account_id: $account_id, digest: $digest, version: $version})",
            "made",
            account_id=account_id,
            digest=digest,
            version=version,
        )
    return True


def links(cur: Any, account_id: str, card_ids: Sequence[str]) -> list[tuple[str, str, str]] | None:
    """The links from or to any of the cards, as (source, target, kind).

    ``None`` when the account's graph is not built, is behind the tables or cannot be read:
    a list by a link is exact, so it never comes from an older graph. The caller's
    transaction goes on either way: everything here is undone to a savepoint.
    """
    cur.execute("SAVEPOINT knowledge_graph")
    try:
        version = _version(cur, account_id)
        _enter(cur)
        if not _graph_exists(cur) or _built(cur, account_id)[1:] != [version]:
            return None
        found: set[tuple[str, str, str]] = set()
        for start in range(0, len(card_ids), _BATCH):
            for pattern in ("(a)-[l:LINKED]->(b:Card)", "(b:Card)-[l:LINKED]->(a)"):
                near, far = ("a", "b") if pattern.startswith("(a)") else ("b", "a")
                rows = _cypher(
                    cur,
                    f"""
                    UNWIND $cards AS wanted
                    MATCH (a:Card) WHERE a.card_id = wanted AND a.account_id = $account_id
                    MATCH {pattern}
                    RETURN [{near}.card_id, {far}.card_id, l.kind]
                    """,
                    "link",
                    cards=list(card_ids[start : start + _BATCH]),
                    account_id=account_id,
                )
                found.update((str(row[0]), str(row[1]), str(row[2])) for row in rows)
        return sorted(found)
    except Exception as exc:
        logger.warning("Knowledge graph is unavailable: %s", type(exc).__name__)
        return None
    finally:
        cur.execute("ROLLBACK TO SAVEPOINT knowledge_graph")
        cur.execute("RELEASE SAVEPOINT knowledge_graph")


__all__ = ["GRAPH", "links", "sync_account"]
