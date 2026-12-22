-- Migration: knowledge_search_scale
-- transaction: true

-- Search and lists in bases of a hundred thousand cards (ADR 0086 section 10).

-- Both forms of the words in one index, so that PostgreSQL finds the passages with several
-- words of a question without reading those with only one.
CREATE INDEX IF NOT EXISTS idx_knowledge_passages_words
    ON public.knowledge_passages USING gin ((words_language || words_plain));
DROP INDEX IF EXISTS public.idx_knowledge_passages_words_language;
DROP INDEX IF EXISTS public.idx_knowledge_passages_words_plain;

-- The words a base uses. A misspelt word is compared with these and not with every text.
CREATE TABLE IF NOT EXISTS public.knowledge_words (
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    word text NOT NULL,
    PRIMARY KEY (base_id, word)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_words_similar
    ON public.knowledge_words USING gin (word public.gin_trgm_ops);
DROP INDEX IF EXISTS public.idx_knowledge_passages_body_trgm;

INSERT INTO public.knowledge_words (base_id, word)
SELECT DISTINCT p.base_id, found.word
  FROM public.knowledge_passages p
 CROSS JOIN LATERAL unnest(tsvector_to_array(p.words_plain)) AS found(word)
 WHERE char_length(found.word) BETWEEN 4 AND 60 AND found.word !~ '[0-9]'
ON CONFLICT DO NOTHING;

-- The tags of a card and every branch its categories are in, for the filters of lists and
-- search: "Paints" finds what is in "Paints / Metal" too.
CREATE OR REPLACE FUNCTION public.knowledge_card_labels(content jsonb) RETURNS text[]
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    AS $$
    SELECT ARRAY(
        SELECT 'category:' || lower(array_to_string(parts[1:depth], ' / '))
          FROM jsonb_array_elements_text(content -> 'categories') AS category(path)
         CROSS JOIN LATERAL string_to_array(category.path, ' / ') AS parts
         CROSS JOIN LATERAL generate_series(1, cardinality(parts)) AS depth
         UNION
        SELECT 'tag:' || lower(tag)
          FROM jsonb_array_elements_text(content -> 'tags') AS item(tag))
$$;
CREATE INDEX IF NOT EXISTS idx_knowledge_card_revisions_labels
    ON public.knowledge_card_revisions USING gin (public.knowledge_card_labels(content_jsonb));
