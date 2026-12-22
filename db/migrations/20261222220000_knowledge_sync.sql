-- Migration: knowledge_sync
-- transaction: true

-- What a workflow filled from another system (ADR 0086 section 12): the record of the source,
-- a hash of its row and the card made from it. A record without a card is a file whose rows
-- are records of their own.
CREATE TABLE IF NOT EXISTS public.knowledge_sync_records (
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    workflow_id text NOT NULL,
    sync_set text NOT NULL CHECK (char_length(sync_set) BETWEEN 1 AND 500),
    record_key text NOT NULL CHECK (char_length(record_key) BETWEEN 1 AND 500),
    source_hash text NOT NULL,
    card_id uuid REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    -- Only a card this set created is unpublished with its record.
    owned boolean DEFAULT true NOT NULL,
    -- The card was unpublished because the record was gone, not by a person.
    gone_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (base_id, workflow_id, sync_set, record_key)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_sync_records_card
    ON public.knowledge_sync_records (card_id) WHERE card_id IS NOT NULL;

-- The records of another system the cards of a draft were made from, and those that are gone.
ALTER TABLE public.knowledge_drafts
    ADD COLUMN IF NOT EXISTS sync_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CONSTRAINT knowledge_drafts_sync_check CHECK (jsonb_typeof(sync_jsonb) = 'object'::text);
