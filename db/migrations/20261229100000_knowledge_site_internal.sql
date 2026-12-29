-- Migration: knowledge_site_internal
-- transaction: true

-- A key for a system that only employees use, such as a CRM: it may open closed bases.
ALTER TABLE public.knowledge_sites
    ADD COLUMN IF NOT EXISTS internal boolean DEFAULT false NOT NULL;
