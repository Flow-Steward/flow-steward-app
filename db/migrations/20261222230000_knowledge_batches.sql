-- Migration: knowledge_batches
-- transaction: true

-- Files of prepared cards and the one-time links they arrive by (ADR 0086 sections 6 and 11).

-- What a draft knows about the file it was filled from. The file itself is not kept: its good
-- lines are cards of the draft, and only what is wrong with the others stays here.
CREATE TABLE IF NOT EXISTS public.knowledge_batches (
    draft_id uuid PRIMARY KEY REFERENCES public.knowledge_drafts(id) ON DELETE CASCADE,
    -- The number of the last line read, so that a second file continues the count.
    last_line integer DEFAULT 0 NOT NULL CHECK (last_line >= 0),
    -- Lines that say what the published card says already.
    unchanged integer DEFAULT 0 NOT NULL CHECK (unchanged >= 0),
    -- The date the data in the file is from.
    exported_on date,
    -- Lines that are not in the draft, with their errors. Nothing is published while there
    -- are any.
    problems_jsonb jsonb DEFAULT '[]'::jsonb NOT NULL
        CHECK (jsonb_typeof(problems_jsonb) = 'array'::text),
    -- IDs of the published cards of the same types that no line names. They stay as they are.
    missing_jsonb jsonb DEFAULT '[]'::jsonb NOT NULL
        CHECK (jsonb_typeof(missing_jsonb) = 'array'::text),
    -- IDs of the cards published after the date of the file.
    newer_jsonb jsonb DEFAULT '[]'::jsonb NOT NULL
        CHECK (jsonb_typeof(newer_jsonb) = 'array'::text),
    updated_at timestamp with time zone DEFAULT now() NOT NULL
);

-- Links an assistant sends one file to, once and within minutes. Only a hash is kept.
CREATE TABLE IF NOT EXISTS public.knowledge_upload_links (
    token_hash text PRIMARY KEY,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    -- cards: a file of prepared cards; original: a document that cards are made from.
    purpose text NOT NULL CHECK (purpose = ANY (ARRAY['cards'::text, 'original'::text])),
    -- Who asked for the link, and what was said about the file.
    caller_jsonb jsonb NOT NULL CHECK (jsonb_typeof(caller_jsonb) = 'object'::text),
    options_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CHECK (jsonb_typeof(options_jsonb) = 'object'::text),
    expires_at timestamp with time zone NOT NULL
);

-- A card of a draft may have a type that the draft only proposes, under the ID it will have.
ALTER TABLE public.knowledge_draft_cards
    DROP CONSTRAINT IF EXISTS knowledge_draft_cards_type_id_fkey;
