-- Migration: knowledge_trash
-- transaction: true

-- A deleted base or card waits in the trash, as everything else does.
ALTER TABLE public.knowledge_bases
    ADD COLUMN IF NOT EXISTS deleted_at timestamp with time zone,
    ADD COLUMN IF NOT EXISTS deleted_by text,
    ADD COLUMN IF NOT EXISTS restore_status text;

ALTER TABLE public.knowledge_bases DROP CONSTRAINT IF EXISTS knowledge_bases_trash_check;
ALTER TABLE public.knowledge_bases ADD CONSTRAINT knowledge_bases_trash_check CHECK (
    (deleted_at IS NULL AND restore_status IS NULL)
    OR (deleted_at IS NOT NULL AND status = 'archived'::text AND origin = 'company'::text
        AND restore_status IS NOT NULL
        AND restore_status = ANY (ARRAY['active'::text, 'archived'::text])));

ALTER TABLE public.knowledge_cards
    ADD COLUMN IF NOT EXISTS deleted_at timestamp with time zone,
    ADD COLUMN IF NOT EXISTS deleted_by text,
    ADD COLUMN IF NOT EXISTS was_published boolean DEFAULT false NOT NULL,
    ADD COLUMN IF NOT EXISTS erase_files boolean DEFAULT false NOT NULL;

ALTER TABLE public.knowledge_cards DROP CONSTRAINT IF EXISTS knowledge_cards_trash_check;
ALTER TABLE public.knowledge_cards ADD CONSTRAINT knowledge_cards_trash_check CHECK (
    deleted_at IS NULL OR published_revision IS NULL);

CREATE INDEX IF NOT EXISTS idx_knowledge_cards_trash
    ON public.knowledge_cards (account_id, deleted_at) WHERE deleted_at IS NOT NULL;
