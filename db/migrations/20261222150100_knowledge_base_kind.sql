-- Migration: knowledge_base_kind
-- transaction: true

-- What a knowledge base holds and what it belongs to (ADR 0086 section 1). Existing bases
-- hold general knowledge of the whole company. Neither choice changes access.

ALTER TABLE public.knowledge_bases ADD COLUMN IF NOT EXISTS kind text DEFAULT 'general'::text NOT NULL
    CONSTRAINT knowledge_bases_kind_check
    CHECK (kind = ANY (ARRAY['general'::text, 'system'::text, 'catalogue'::text]));
ALTER TABLE public.knowledge_bases ADD COLUMN IF NOT EXISTS belongs_to text DEFAULT 'company'::text NOT NULL
    CONSTRAINT knowledge_bases_belongs_to_check
    CHECK (belongs_to = ANY (ARRAY['company'::text, 'workspace'::text, 'project'::text]));
ALTER TABLE public.knowledge_bases ADD COLUMN IF NOT EXISTS workspace_id uuid
    CONSTRAINT knowledge_bases_workspace_id_fkey
    REFERENCES public.workspaces(id) ON DELETE SET NULL;
ALTER TABLE public.knowledge_bases ADD COLUMN IF NOT EXISTS project_id uuid
    CONSTRAINT knowledge_bases_project_id_fkey
    REFERENCES public.projects(id) ON DELETE SET NULL;
