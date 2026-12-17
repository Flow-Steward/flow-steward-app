"""Erase the connection credential a finished run was given (ADR 0083).

The encrypted value lives in three places that outlast the run: the launch
envelope, the checkpoint and the replay snapshot artifact. Each is overwritten or
deleted once the run and every child it started have ended. Only runs of a
workflow that takes a connection credential from its run are touched, and the
runs that passed the credential down to them; every other run keeps its restart.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

from core.application.jobs.job_invocation_artifacts import ERASED_REPLAY_POINTER

logger = logging.getLogger(__name__)

#: A run in one of these states never continues. An interrupted step can still be
#: retried with the same credential, so its run is not in this list.
_ENDED_STATUSES = ("completed", "failed", "cancelled", "max_iterations")
#: Long enough for the worker to write its last checkpoint and reports.
GRACE_SECONDS = 300
BATCH_LIMIT = 50
ERASED_AT_META_KEY = "run_credential_erased_at"

_CANDIDATES_SQL = """
    SELECT o.job_id::text
      FROM job_dispatch_outbox AS o
      JOIN jobs AS j ON j.id = o.job_id
     WHERE o.holds_run_credential
       AND lower(j.status) = ANY(%s)
       AND COALESCE(j.finished_at, j.started_at) < now() - (%s * interval '1 second')
       -- A child still reads its authority from its parent's envelope.
       AND NOT EXISTS (
           SELECT 1
             FROM jsonb_object_keys(COALESCE(j.meta->'invoke_children', '{}'::jsonb)) AS k(id)
             JOIN jobs AS c ON c.id = k.id::uuid
             LEFT JOIN job_dispatch_outbox AS co ON co.job_id = c.id
            WHERE co.holds_run_credential OR NOT lower(c.status) = ANY(%s)
       )
     ORDER BY o.updated_at
     LIMIT %s
"""


def _inline_ciphertexts(value: Any) -> set[str]:
    from core.infrastructure.security.secret_reference import as_secret_reference

    found: set[str] = set()
    pending = [value]
    while pending:
        item = pending.pop()
        reference = as_secret_reference(item)
        if reference is not None:
            if reference.is_inline:
                found.add(reference.ciphertext)
        elif isinstance(item, Mapping):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
    return found


def _erased_envelope(encrypted_envelope: str) -> tuple[str, set[str]]:
    """The envelope without its supplied values, and the values it held.

    An envelope that cannot be decrypted is replaced whole: its values were
    encrypted with the same key, so no copy of them can be read either.
    """
    from core.application.auth.secrets import decrypt_secret, encrypt_secret

    try:
        envelope = json.loads(decrypt_secret(encrypted_envelope))
    except Exception:
        return encrypt_secret("{}"), set()
    values = _inline_ciphertexts(envelope)
    text = json.dumps(envelope)
    for value in values:
        text = text.replace(value, _filler(value))
    return encrypt_secret(text), values


def _filler(value: str) -> str:
    """Same length, so a checkpoint blob keeps its encoding."""
    return "0" * len(value)


def _overwrite_checkpoints(cur: Any, thread_id: str, values: set[str]) -> None:
    for value in sorted(values):
        raw, filler = value.encode("ascii"), _filler(value)
        for table in ("checkpoint_blobs", "checkpoint_writes"):
            cur.execute(
                f"SELECT ctid::text, blob FROM {table} "  # nosec B608 - fixed table names
                "WHERE thread_id = %s AND position(%s::bytea IN blob) > 0 FOR UPDATE",
                (thread_id, raw),
            )
            for row in cur.fetchall():
                ctid, blob = row[0], bytes(row[1])
                cur.execute(
                    f"UPDATE {table} SET blob = %s WHERE ctid = %s::tid",  # nosec B608
                    (blob.replace(raw, filler.encode("ascii")), ctid),
                )
        cur.execute(
            """
            UPDATE checkpoints
               SET checkpoint = replace(checkpoint::text, %s, %s)::jsonb,
                   metadata = replace(metadata::text, %s, %s)::jsonb
             WHERE thread_id = %s
               AND (position(%s IN checkpoint::text) > 0 OR position(%s IN metadata::text) > 0)
            """,
            (value, filler, value, filler, thread_id, value, value),
        )


def _delete_replay_snapshot(artifact_plane: Any, pointer: Any) -> None:
    artifact_id = str((pointer if isinstance(pointer, Mapping) else {}).get("artifact_id") or "")
    if not artifact_id:
        return
    if artifact_plane is None:
        raise RuntimeError("Artifact storage is not available")
    deleted = artifact_plane.delete_artifact(artifact_id)
    if not deleted and artifact_plane.get_artifact(artifact_id) is not None:
        raise RuntimeError("The replay snapshot could not be deleted")


def _erase_one(bl: Any, job_id: str, *, artifact_plane: Any) -> bool:
    from core.infrastructure.db.db_pool import transaction_connection

    with transaction_connection(bl.conn) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT o.encrypted_envelope, j.thread_id, j.meta->'replay_snapshot'
              FROM jobs AS j
              JOIN job_dispatch_outbox AS o ON o.job_id = j.id
             WHERE j.id = %s::uuid AND o.holds_run_credential AND lower(j.status) = ANY(%s)
               FOR UPDATE
            """,
            (job_id, list(_ENDED_STATUSES)),
        )
        row = cur.fetchone()
        if row is None:
            return False
        envelope, values = _erased_envelope(str(row[0] or ""))
        _overwrite_checkpoints(cur, str(row[1] or ""), values)
        cur.execute(
            """
            UPDATE job_dispatch_outbox
               SET encrypted_envelope = %s, holds_run_credential = false, updated_at = now()
             WHERE job_id = %s::uuid
            """,
            (envelope, job_id),
        )
        # A child the credential was passed to without using it as one holds a copy too.
        cur.execute(
            """
            UPDATE job_dispatch_outbox AS o
               SET holds_run_credential = true
              FROM jobs AS parent
             CROSS JOIN LATERAL jsonb_object_keys(
                 COALESCE(parent.meta->'invoke_children', '{}'::jsonb)) AS k(id)
              JOIN jobs AS child ON child.id = k.id::uuid
             WHERE parent.id = %s::uuid AND o.job_id = child.id
               AND child.meta->>%s IS NULL
            """,
            (job_id, ERASED_AT_META_KEY),
        )
        cur.execute(
            """
            UPDATE jobs
               SET meta = COALESCE(meta, '{}'::jsonb) || jsonb_build_object(%s::text, now())
                   || CASE WHEN meta ? 'replay_snapshot'
                           THEN jsonb_build_object('replay_snapshot', %s::jsonb)
                           ELSE '{}'::jsonb END
             WHERE id = %s::uuid
            """,
            (ERASED_AT_META_KEY, json.dumps(ERASED_REPLAY_POINTER), job_id),
        )
        # Last: a failure here rolls the rows back and the next pass starts over.
        _delete_replay_snapshot(artifact_plane, row[2])
    return True


def erase_finished_run_credentials(
    bl: Any, *, artifact_plane: Any, grace_seconds: int = GRACE_SECONDS, limit: int = BATCH_LIMIT
) -> dict[str, int]:
    """Erase one bounded batch; a run that fails is tried again after the others."""
    ended = list(_ENDED_STATUSES)
    with bl.conn.cursor() as cur:
        cur.execute(_CANDIDATES_SQL, (ended, int(grace_seconds), ended, int(limit)))
        job_ids = [str(row[0]) for row in cur.fetchall()]
    erased = failed = 0
    for job_id in job_ids:
        try:
            erased += int(_erase_one(bl, job_id, artifact_plane=artifact_plane))
        except Exception as exc:
            failed += 1
            logger.warning(
                "Run credential was not erased for job %s: %s", job_id, type(exc).__name__
            )
            with bl.conn.cursor() as cur:
                cur.execute(
                    "UPDATE job_dispatch_outbox SET updated_at = now() WHERE job_id = %s::uuid",
                    (job_id,),
                )
    return {"erased": erased, "failed": failed}


__all__ = ["ERASED_AT_META_KEY", "GRACE_SECONDS", "erase_finished_run_credentials"]
