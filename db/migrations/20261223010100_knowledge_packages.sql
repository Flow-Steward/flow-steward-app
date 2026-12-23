-- Knowledge bases that come with an extension (ADR 0086 section 13): which extension
-- brought a base, and what was published from it. And the categories a company's base
-- starts with when it is made from a template.
ALTER TABLE public.knowledge_bases
    ADD COLUMN IF NOT EXISTS package_extension_id text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS package_artifact_id text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS package_version text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS package_publisher text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS package_sha256 text DEFAULT ''::text NOT NULL,
    ADD COLUMN IF NOT EXISTS starting_categories jsonb DEFAULT '[]'::jsonb NOT NULL;

ALTER TABLE public.knowledge_bases
    DROP CONSTRAINT IF EXISTS knowledge_bases_starting_categories_check;
ALTER TABLE public.knowledge_bases ADD CONSTRAINT knowledge_bases_starting_categories_check
    CHECK (jsonb_typeof(starting_categories) = 'array'::text);

ALTER TABLE public.knowledge_bases DROP CONSTRAINT IF EXISTS knowledge_bases_package_check;
ALTER TABLE public.knowledge_bases ADD CONSTRAINT knowledge_bases_package_check CHECK (
    (origin = 'publisher'::text) = (package_extension_id <> ''::text)
    AND (origin = 'company'::text OR read_only));

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_bases_package
    ON public.knowledge_bases (account_id, package_extension_id, package_artifact_id)
    WHERE origin = 'publisher'::text;
