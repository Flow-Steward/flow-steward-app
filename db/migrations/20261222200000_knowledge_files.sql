-- Migration: knowledge_files
-- transaction: true

-- The original files of a knowledge base and their versions (ADR 0086 sections 5 and 6).

-- Every object in the file storage, written before its upload and deleted after the storage
-- confirmed the removal. An object without a version is not needed any more, so files are
-- never searched for in the storage. No foreign keys: the row outlives its base.
CREATE TABLE IF NOT EXISTS public.knowledge_file_objects (
    artifact_id text PRIMARY KEY,
    account_id uuid NOT NULL,
    base_id uuid NOT NULL,
    -- Set when its version is deleted. Without a version and without this, an upload is
    -- going on or was interrupted.
    removing boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE IF NOT EXISTS public.knowledge_files (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 255),
    -- A file may hold more than its cards, such as a purchase price.
    admins_only boolean DEFAULT false NOT NULL,
    latest_version integer DEFAULT 1 NOT NULL CHECK (latest_version > 0),
    created_by text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_knowledge_files_base ON public.knowledge_files (base_id, name);

CREATE TABLE IF NOT EXISTS public.knowledge_file_versions (
    file_id uuid NOT NULL REFERENCES public.knowledge_files(id) ON DELETE CASCADE,
    version integer NOT NULL CHECK (version > 0),
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    artifact_id text NOT NULL REFERENCES public.knowledge_file_objects(artifact_id),
    file_name text NOT NULL CHECK (char_length(file_name) BETWEEN 1 AND 255),
    content_type text DEFAULT ''::text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    sha256 text NOT NULL,
    document_date date,
    -- How it arrived: interface, mcp, workflow.
    arrived_via text DEFAULT 'interface'::text NOT NULL,
    job_id uuid REFERENCES public.jobs(id) ON DELETE SET NULL,
    added_by text DEFAULT ''::text NOT NULL,
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    -- A published card referred to it once. After the last such revision it goes at once;
    -- a file that no card ever used waits for some days.
    was_used boolean DEFAULT false NOT NULL,
    PRIMARY KEY (file_id, version),
    CONSTRAINT ux_knowledge_file_versions_artifact UNIQUE (artifact_id),
    -- The same content is stored once in a base.
    CONSTRAINT ux_knowledge_file_versions_content UNIQUE (base_id, sha256)
);

-- Which kept revision or draft of a card refers to a version. It goes with either of them.
CREATE TABLE IF NOT EXISTS public.knowledge_file_uses (
    file_id uuid NOT NULL,
    version integer NOT NULL,
    card_id uuid NOT NULL,
    revision integer,
    draft_id uuid,
    CONSTRAINT knowledge_file_uses_version_fkey
        FOREIGN KEY (file_id, version)
        REFERENCES public.knowledge_file_versions(file_id, version) ON DELETE CASCADE,
    CONSTRAINT knowledge_file_uses_revision_fkey
        FOREIGN KEY (card_id, revision)
        REFERENCES public.knowledge_card_revisions(card_id, revision) ON DELETE CASCADE,
    CONSTRAINT knowledge_file_uses_draft_fkey
        FOREIGN KEY (draft_id, card_id)
        REFERENCES public.knowledge_draft_cards(draft_id, card_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_file_uses_by CHECK ((revision IS NULL) <> (draft_id IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_file_uses_revision
    ON public.knowledge_file_uses (file_id, version, card_id, revision) WHERE revision IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_file_uses_draft
    ON public.knowledge_file_uses (file_id, version, draft_id, card_id) WHERE draft_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_knowledge_file_uses_card
    ON public.knowledge_file_uses (card_id, revision);
CREATE INDEX IF NOT EXISTS idx_knowledge_file_uses_draft
    ON public.knowledge_file_uses (draft_id, card_id) WHERE draft_id IS NOT NULL;

-- Links an assistant opens one file with, once and within minutes. Only a hash is kept.
CREATE TABLE IF NOT EXISTS public.knowledge_file_links (
    token_hash text PRIMARY KEY,
    file_id uuid NOT NULL,
    version integer NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT knowledge_file_links_version_fkey
        FOREIGN KEY (file_id, version)
        REFERENCES public.knowledge_file_versions(file_id, version) ON DELETE CASCADE
);
