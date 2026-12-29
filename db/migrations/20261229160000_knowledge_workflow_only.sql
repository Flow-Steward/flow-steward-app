-- Migration: knowledge_workflow_only
-- transaction: true

-- A base whose cards come from another system: only workflows change them. And when a
-- workflow last brought a base up to date.
ALTER TABLE public.knowledge_bases
    ADD COLUMN IF NOT EXISTS workflow_only boolean DEFAULT false NOT NULL,
    ADD COLUMN IF NOT EXISTS filled_at timestamp with time zone;

ALTER TABLE public.knowledge_bases DROP CONSTRAINT IF EXISTS knowledge_bases_workflow_only_check;
ALTER TABLE public.knowledge_bases ADD CONSTRAINT knowledge_bases_workflow_only_check CHECK (
    NOT workflow_only OR (workflow_update AND NOT read_only));
