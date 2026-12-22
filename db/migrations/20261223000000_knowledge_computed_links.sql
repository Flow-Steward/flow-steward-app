-- Migration: knowledge_computed_links
-- transaction: true

-- Links that follow from data (ADR 0086 section 10): counted by a query of the company or by
-- an assistant, with a strength and a number of cases. A set is replaced as a whole and never
-- touches the links people wrote, which are in knowledge_relations.
CREATE TABLE IF NOT EXISTS public.knowledge_computed_sets (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    -- The base of the first card of every pair, and of the second.
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    to_base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    kind text NOT NULL,
    -- workflow:<id>, or assistant.
    source text NOT NULL,
    -- What an assistant sent waits until an administrator confirms it.
    status text DEFAULT 'active'::text NOT NULL CHECK (status IN ('active', 'waiting')),
    author text NOT NULL,
    -- How it was counted, in the words of whoever sent it.
    note text DEFAULT ''::text NOT NULL CHECK (char_length(note) <= 2000),
    counts_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CHECK (jsonb_typeof(counts_jsonb) = 'object'::text),
    calculated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_computed_sets_active
    ON public.knowledge_computed_sets (base_id, to_base_id, kind, source) WHERE status = 'active';
CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_computed_sets_waiting
    ON public.knowledge_computed_sets (base_id, to_base_id, kind, author)
    WHERE status = 'waiting';
CREATE INDEX IF NOT EXISTS idx_knowledge_computed_sets_account
    ON public.knowledge_computed_sets (account_id, status);

CREATE TABLE IF NOT EXISTS public.knowledge_computed_links (
    set_id uuid NOT NULL REFERENCES public.knowledge_computed_sets(id) ON DELETE CASCADE,
    source_card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    target_card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    strength double precision NOT NULL,
    cases integer NOT NULL CHECK (cases > 0),
    PRIMARY KEY (set_id, source_card_id, target_card_id),
    CHECK (source_card_id <> target_card_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_computed_links_source
    ON public.knowledge_computed_links (source_card_id);
CREATE INDEX IF NOT EXISTS idx_knowledge_computed_links_target
    ON public.knowledge_computed_links (target_card_id);
