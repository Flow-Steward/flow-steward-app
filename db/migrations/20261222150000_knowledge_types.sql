-- Migration: knowledge_types
-- transaction: true

-- Card types with their own fields (ADR 0086 section 5). The type a card named with a word
-- becomes a type without fields. The text of the cards does not change.

CREATE TABLE IF NOT EXISTS public.knowledge_types (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    definition_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CHECK (jsonb_typeof(definition_jsonb) = 'object'::text),
    -- Grows with every change, so that a stale one is refused.
    revision integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_types_name
    ON public.knowledge_types (base_id, lower(name));

-- An index on the reference keeps deleting a type from reading every revision.
ALTER TABLE public.knowledge_card_revisions ADD COLUMN IF NOT EXISTS type_id uuid
    CONSTRAINT knowledge_card_revisions_type_id_fkey
    REFERENCES public.knowledge_types(id) ON DELETE SET NULL;
ALTER TABLE public.knowledge_draft_cards ADD COLUMN IF NOT EXISTS type_id uuid
    CONSTRAINT knowledge_draft_cards_type_id_fkey
    REFERENCES public.knowledge_types(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_knowledge_card_revisions_type
    ON public.knowledge_card_revisions (type_id) WHERE type_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_knowledge_draft_cards_type
    ON public.knowledge_draft_cards (type_id) WHERE type_id IS NOT NULL;

-- Labels still in use: on the current or last text of a card, or in a draft. Only cards
-- without a type take part, so that running this again changes nothing.
INSERT INTO public.knowledge_types (base_id, name, created_by, updated_by)
SELECT DISTINCT ON (labels.base_id, lower(labels.name)) labels.base_id, labels.name, 'upgrade', 'upgrade'
  FROM (
        SELECT r.base_id, btrim(r.content_jsonb ->> 'entity_type') AS name
          FROM public.knowledge_card_revisions r
          JOIN public.knowledge_cards c ON c.id = r.card_id
           AND r.revision = COALESCE(c.published_revision, c.last_revision)
         WHERE r.type_id IS NULL
         UNION
        SELECT d.base_id, btrim(k.content_jsonb ->> 'entity_type')
          FROM public.knowledge_draft_cards k
          JOIN public.knowledge_drafts d ON d.id = k.draft_id
         WHERE k.type_id IS NULL
       ) AS labels
 WHERE labels.name <> ''
 -- "Service" wins over "service", whatever the sorting rules of the database.
 ORDER BY labels.base_id, lower(labels.name), labels.name COLLATE "C"
ON CONFLICT DO NOTHING;

UPDATE public.knowledge_card_revisions r
   SET type_id = t.id
  FROM public.knowledge_types t
 WHERE r.type_id IS NULL AND t.base_id = r.base_id
   AND lower(t.name) = lower(btrim(r.content_jsonb ->> 'entity_type'));

UPDATE public.knowledge_draft_cards k
   SET type_id = t.id
  FROM public.knowledge_drafts d, public.knowledge_types t
 WHERE k.type_id IS NULL AND d.id = k.draft_id AND t.base_id = d.base_id
   AND lower(t.name) = lower(btrim(k.content_jsonb ->> 'entity_type'));
