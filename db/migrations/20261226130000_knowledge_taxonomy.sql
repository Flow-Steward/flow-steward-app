-- Migration: knowledge_taxonomy
-- transaction: true

ALTER TABLE public.knowledge_bases ADD COLUMN IF NOT EXISTS taxonomy_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(taxonomy_jsonb) = 'object'::text);
