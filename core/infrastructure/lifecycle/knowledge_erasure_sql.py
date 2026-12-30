"""Erase the knowledge that a temporary table names (ADR 0086 §6).

The table ``erased`` has the columns of ``knowledge_erasures``. It is filled from the record of
an installation after a restore, and by the cleanup from the trash.
"""

from __future__ import annotations

#: The statements of ``knowledge_erasures_reapply.sql``; a test keeps the two the same.
ERASE_SQL = """
DELETE FROM public.knowledge_draft_cards r USING erased e WHERE r.card_id = e.card_id;
UPDATE public.knowledge_batches b
   SET problems_jsonb = COALESCE((
       SELECT jsonb_agg(line.item ORDER BY line.place)
         FROM jsonb_array_elements(b.problems_jsonb) WITH ORDINALITY AS line(item, place)
        WHERE COALESCE(line.item ->> 'card_id', '') NOT IN (
            SELECT e.card_id::text FROM erased e WHERE e.card_id IS NOT NULL)), '[]'::jsonb)
 WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(b.problems_jsonb) AS line(item)
                 JOIN erased e ON line.item ->> 'card_id' = e.card_id::text);
DELETE FROM public.knowledge_cards c USING erased e
 WHERE c.id = e.card_id AND c.base_id = e.base_id;
UPDATE public.knowledge_file_objects o SET removing = true
  FROM public.knowledge_file_versions v JOIN erased e ON e.file_id = v.file_id
 WHERE v.artifact_id = o.artifact_id;
DELETE FROM public.knowledge_files f USING erased e
 WHERE f.id = e.file_id AND f.base_id = e.base_id;
DELETE FROM public.knowledge_bases b USING erased e
 WHERE b.id = e.base_id AND e.card_id IS NULL AND e.file_id IS NULL;
DELETE FROM public.knowledge_words w
 WHERE w.base_id IN (SELECT e.base_id FROM erased e WHERE e.card_id IS NOT NULL)
   AND (w.base_id, w.word) NOT IN (
       SELECT p.base_id, found.word FROM public.knowledge_passages p
        CROSS JOIN LATERAL unnest(tsvector_to_array(p.words_plain)) AS found(word)
        WHERE p.base_id IN (SELECT e.base_id FROM erased e WHERE e.card_id IS NOT NULL));
INSERT INTO public.knowledge_erasures (base_id, card_id, account_id, erased_by, erased_at, file_id)
SELECT base_id, card_id, account_id, erased_by, erased_at, file_id FROM erased
ON CONFLICT DO NOTHING;
""".strip()

__all__ = ["ERASE_SQL"]
