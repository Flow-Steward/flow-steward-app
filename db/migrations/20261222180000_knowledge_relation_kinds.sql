-- Migration: knowledge_relation_kinds
-- transaction: true

-- Kinds of links a company defined itself (ADR 0086 section 5). They belong to the account,
-- because a link may lead to another base.
CREATE TABLE IF NOT EXISTS public.knowledge_relation_kinds (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    -- Read from the card that has the link, and from the card it leads to. An empty second
    -- name means that the link reads the same from both.
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    reverse_name text DEFAULT ''::text NOT NULL CHECK (char_length(reverse_name) <= 200),
    -- What the link says. Assistants read it.
    meaning text DEFAULT ''::text NOT NULL CHECK (char_length(meaning) <= 2000),
    -- The card types it connects. Empty: any card.
    from_type_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    to_type_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    -- Existing links keep a hidden kind; new ones cannot have it.
    hidden boolean DEFAULT false NOT NULL,
    -- Grows with every change, so that a stale one is refused.
    revision integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_relation_kinds_name
    ON public.knowledge_relation_kinds (account_id, lower(name));

-- One table holds links of every kind: the code of a built-in one or the ID of one above.
ALTER TABLE public.knowledge_relations DROP CONSTRAINT IF EXISTS knowledge_relations_kind_check;
ALTER TABLE public.knowledge_relations ADD CONSTRAINT knowledge_relations_kind_check
    CHECK (kind ~ '^[a-z0-9_-]{1,64}$'::text);

-- What a draft proposes to add, such as a new kind of link, by sort. Nothing that depends on
-- it is published until an administrator has decided.
ALTER TABLE public.knowledge_drafts ADD COLUMN IF NOT EXISTS
    proposals_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CHECK (jsonb_typeof(proposals_jsonb) = 'object'::text);
