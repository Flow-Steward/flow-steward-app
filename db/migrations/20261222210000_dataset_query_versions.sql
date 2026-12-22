-- Migration: dataset_query_versions
-- transaction: true

-- Versions of saved dataset queries (ADR 0086 section 16): the baseline objects of db/schema
-- with IF NOT EXISTS. Every query that has no version yet keeps its present text as an
-- approved version, and legacy_version remembers it for the steps that name no version.
-- Steps, snapshots and old revisions are not touched. Queries installed with an extension
-- are versioned by its release.

ALTER TABLE public.dataset_query_templates ADD COLUMN IF NOT EXISTS legacy_version integer;

CREATE TABLE IF NOT EXISTS public.dataset_query_versions (
    query_template_id text NOT NULL
        REFERENCES public.dataset_query_templates(query_template_id) ON DELETE CASCADE,
    version integer NOT NULL CHECK (version > 0),
    query_language text NOT NULL,
    query_definition_jsonb jsonb NOT NULL,
    params_schema_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL,
    output_schema_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL,
    -- What the figures mean, in words: measure, period, time zone, exclusions and so on.
    explanation_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL,
    -- The knowledge cards the query relies on: base_id, card_id, revision.
    knowledge_cards_jsonb jsonb DEFAULT '[]'::jsonb NOT NULL,
    origin text NOT NULL
        CHECK (origin = ANY (ARRAY['browser'::text, 'token'::text, 'import'::text, 'upgrade'::text])),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    approved_at timestamp with time zone,
    approved_by text,
    CHECK ((approved_at IS NULL) = (approved_by IS NULL)),
    PRIMARY KEY (query_template_id, version)
);

WITH unversioned AS (
    INSERT INTO public.dataset_query_versions (
        query_template_id, version, query_language, query_definition_jsonb,
        params_schema_jsonb, output_schema_jsonb, origin, created_at, created_by,
        approved_at, approved_by
    )
    SELECT q.query_template_id, GREATEST(q.version, 1), q.query_language,
           q.query_definition_jsonb, q.params_schema_jsonb, q.output_schema_jsonb,
           'upgrade', q.updated_at, q.created_by, now(), 'upgrade'
      FROM public.dataset_query_templates q
     WHERE NOT (q.validation_result_jsonb ? 'projection_bridge')
       AND NOT EXISTS (
           SELECT 1 FROM public.dataset_query_versions v
            WHERE v.query_template_id = q.query_template_id
       )
    RETURNING query_template_id, version
)
UPDATE public.dataset_query_templates q
   SET legacy_version = unversioned.version, version = unversioned.version
  FROM unversioned
 WHERE q.query_template_id = unversioned.query_template_id;
