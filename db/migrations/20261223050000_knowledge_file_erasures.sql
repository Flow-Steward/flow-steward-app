-- Migration: knowledge_file_erasures
-- transaction: true

-- An original that was deleted, with a card or alone, is also deleted again after an older
-- backup is restored (ADR 0086 section 6).
ALTER TABLE public.knowledge_erasures ADD COLUMN IF NOT EXISTS file_id uuid;

DROP INDEX IF EXISTS public.ux_knowledge_erasures_target;
CREATE UNIQUE INDEX ux_knowledge_erasures_target
    ON public.knowledge_erasures (
        base_id,
        COALESCE(card_id, '00000000-0000-0000-0000-000000000000'::uuid),
        COALESCE(file_id, '00000000-0000-0000-0000-000000000000'::uuid));
