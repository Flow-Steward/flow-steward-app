-- Run by db_restore.sh after a restore, with the temporary table "erased" filled from
-- the installation's own record (ADR 0086 section 6). Everything that belongs to an
-- erased card or base goes with it through ON DELETE CASCADE.
DELETE FROM public.knowledge_draft_cards r USING erased e WHERE r.card_id = e.card_id;
DELETE FROM public.knowledge_cards c USING erased e
 WHERE c.id = e.card_id AND c.base_id = e.base_id;
DELETE FROM public.knowledge_bases b USING erased e
 WHERE b.id = e.base_id AND e.card_id IS NULL;
INSERT INTO public.knowledge_erasures (base_id, card_id, account_id, erased_by, erased_at)
SELECT base_id, card_id, account_id, erased_by, erased_at FROM erased
ON CONFLICT DO NOTHING;
