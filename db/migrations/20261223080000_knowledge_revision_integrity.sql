-- Migration: knowledge_revision_integrity
-- transaction: true

-- The database itself keeps a published revision in the base of its card, and its validity in
-- order (ADR 0086 section 6). The first of them replaces the reference to the card alone.
ALTER TABLE public.knowledge_card_revisions
    DROP CONSTRAINT IF EXISTS knowledge_card_revisions_card_fkey;
ALTER TABLE public.knowledge_cards DROP CONSTRAINT IF EXISTS knowledge_cards_id_base_key;
ALTER TABLE public.knowledge_cards
    ADD CONSTRAINT knowledge_cards_id_base_key UNIQUE (id, base_id);
ALTER TABLE public.knowledge_card_revisions
    ADD CONSTRAINT knowledge_card_revisions_card_fkey FOREIGN KEY (card_id, base_id)
        REFERENCES public.knowledge_cards(id, base_id) ON DELETE CASCADE;
ALTER TABLE public.knowledge_card_revisions
    DROP CONSTRAINT IF EXISTS knowledge_card_revisions_card_id_fkey;
ALTER TABLE public.knowledge_card_revisions
    DROP CONSTRAINT IF EXISTS knowledge_card_revisions_validity_check;
ALTER TABLE public.knowledge_card_revisions
    ADD CONSTRAINT knowledge_card_revisions_validity_check
        CHECK (published_until > published_from);
