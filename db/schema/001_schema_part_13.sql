-- Company knowledge bases (ADR 0086).
--
-- The migrations db/migrations/20261222*_knowledge_*.sql build the same tables step by
-- step; tests/integration/test_knowledge_types_postgres.py compares the two databases.

CREATE TABLE public.knowledge_bases (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    description text DEFAULT ''::text NOT NULL CHECK (char_length(description) <= 2000),
    language text DEFAULT 'en'::text NOT NULL CHECK (language ~ '^[a-z]{2}$'::text),
    -- Who is responsible for the content. Grants no permission.
    owner_user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    audience text DEFAULT 'administrators'::text NOT NULL
        CHECK (audience = ANY (ARRAY['all_employees'::text, 'operators'::text, 'administrators'::text])),
    -- What the base holds and what it belongs to. They guide the agent that designs
    -- workflows and never change access. The place is empty after its workspace or
    -- project was deleted, until an administrator chooses again.
    kind text DEFAULT 'general'::text NOT NULL
        CONSTRAINT knowledge_bases_kind_check
        CHECK (kind = ANY (ARRAY['general'::text, 'system'::text, 'catalogue'::text])),
    belongs_to text DEFAULT 'company'::text NOT NULL
        CONSTRAINT knowledge_bases_belongs_to_check
        CHECK (belongs_to = ANY (ARRAY['company'::text, 'workspace'::text, 'project'::text])),
    workspace_id uuid
        CONSTRAINT knowledge_bases_workspace_id_fkey
        REFERENCES public.workspaces(id) ON DELETE SET NULL,
    project_id uuid
        CONSTRAINT knowledge_bases_project_id_fkey
        REFERENCES public.projects(id) ON DELETE SET NULL,
    -- What workflows may do with the base (ADR 0086 section 3).
    workflow_read boolean DEFAULT false NOT NULL,
    workflow_update boolean DEFAULT false NOT NULL,
    -- Its cards come from another system: people and assistants cannot change them.
    workflow_only boolean DEFAULT false NOT NULL,
    -- When a workflow last brought it up to date, also when nothing had changed.
    filled_at timestamp with time zone,
    status text DEFAULT 'active'::text NOT NULL
        CHECK (status = ANY (ARRAY['active'::text, 'archived'::text])),
    origin text DEFAULT 'company'::text NOT NULL
        CHECK (origin = ANY (ARRAY['company'::text, 'publisher'::text])),
    read_only boolean DEFAULT false NOT NULL,
    -- The extension that brought a publisher's base, and the content published from it.
    package_extension_id text DEFAULT ''::text NOT NULL,
    package_artifact_id text DEFAULT ''::text NOT NULL,
    package_version text DEFAULT ''::text NOT NULL,
    package_publisher text DEFAULT ''::text NOT NULL,
    package_sha256 text DEFAULT ''::text NOT NULL,
    passage_chars integer DEFAULT 1500 NOT NULL CHECK (passage_chars BETWEEN 300 AND 3000),
    context_chars integer DEFAULT 2500 NOT NULL CHECK (context_chars BETWEEN passage_chars AND 12000),
    taxonomy_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(taxonomy_jsonb) = 'object'::text),
    starting_categories jsonb DEFAULT '[]'::jsonb NOT NULL
        CONSTRAINT knowledge_bases_starting_categories_check
        CHECK (jsonb_typeof(starting_categories) = 'array'::text),
    -- The number of the last publication; see knowledge_card_revisions.
    snapshot_seq bigint DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL,
    -- In the trash since. It is archived there, so that every read stops, and
    -- restore_status is what it returns to.
    deleted_at timestamp with time zone,
    deleted_by text,
    restore_status text,
    CONSTRAINT knowledge_bases_id_account_key UNIQUE (id, account_id),
    CONSTRAINT knowledge_bases_trash_check CHECK (
        (deleted_at IS NULL AND restore_status IS NULL)
        OR (deleted_at IS NOT NULL AND status = 'archived'::text AND origin = 'company'::text
            AND restore_status IS NOT NULL
            AND restore_status = ANY (ARRAY['active'::text, 'archived'::text]))),
    CONSTRAINT knowledge_bases_package_check CHECK (
        (origin = 'publisher'::text) = (package_extension_id <> ''::text)
        AND (origin = 'company'::text OR read_only)),
    CONSTRAINT knowledge_bases_workflow_only_check CHECK (
        NOT workflow_only OR (workflow_update AND NOT read_only))
);

CREATE UNIQUE INDEX ux_knowledge_bases_package
    ON public.knowledge_bases (account_id, package_extension_id, package_artifact_id)
    WHERE origin = 'publisher'::text;

CREATE INDEX idx_knowledge_bases_account ON public.knowledge_bases (account_id, status, audience);

-- The types an administrator creates in a base, each with its fields and its list. The
-- definition is data: a new type or field adds no table and no column.
CREATE TABLE public.knowledge_types (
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

CREATE UNIQUE INDEX ux_knowledge_types_name ON public.knowledge_types (base_id, lower(name));

-- One card. It exists from its first publication; a card nobody published yet lives
-- only in its draft, under the ID it will have here.
CREATE TABLE public.knowledge_cards (
    id uuid PRIMARY KEY,
    base_id uuid NOT NULL,
    account_id uuid NOT NULL,
    card_key text NOT NULL CHECK (char_length(card_key) BETWEEN 1 AND 200),
    owner_user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    last_revision integer DEFAULT 0 NOT NULL,
    -- NULL while the card is unpublished: it is then hidden everywhere at once,
    -- older snapshots included.
    published_revision integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    -- In the trash since. It is unpublished there; the rest says whether it returns as a
    -- published card, and whether its documents are erased with it.
    deleted_at timestamp with time zone,
    deleted_by text,
    was_published boolean DEFAULT false NOT NULL,
    erase_files boolean DEFAULT false NOT NULL,
    CONSTRAINT knowledge_cards_trash_check CHECK (
        deleted_at IS NULL OR published_revision IS NULL),
    CONSTRAINT knowledge_cards_base_fkey FOREIGN KEY (base_id, account_id)
        REFERENCES public.knowledge_bases(id, account_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_cards_base_card_key UNIQUE (base_id, card_key),
    CONSTRAINT knowledge_cards_id_account_key UNIQUE (id, account_id),
    CONSTRAINT knowledge_cards_id_base_key UNIQUE (id, base_id)
);

CREATE INDEX idx_knowledge_cards_owner ON public.knowledge_cards (account_id, owner_user_id);

CREATE INDEX idx_knowledge_cards_trash ON public.knowledge_cards (account_id, deleted_at)
    WHERE deleted_at IS NOT NULL;

-- Published revisions only. A revision is valid from published_from up to, not
-- including, published_until, both numbers of the base's snapshot_seq.
CREATE TABLE public.knowledge_card_revisions (
    card_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    content_jsonb jsonb NOT NULL CHECK (jsonb_typeof(content_jsonb) = 'object'::text),
    -- The values of the type's fields by key, and under "_hidden" those of the types the
    -- card had before. The fields of the system description standard are kept apart, so
    -- that equal keys do not conflict.
    type_id uuid
        CONSTRAINT knowledge_card_revisions_type_id_fkey
        REFERENCES public.knowledge_types(id) ON DELETE SET NULL,
    fields_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(fields_jsonb) = 'object'::text),
    standard_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(standard_jsonb) = 'object'::text),
    content_hash text NOT NULL,
    published_from bigint NOT NULL,
    published_until bigint,
    author text DEFAULT ''::text NOT NULL,
    published_by text DEFAULT ''::text NOT NULL,
    published_at timestamp with time zone DEFAULT now() NOT NULL,
    -- How the revision arrived: interface, mcp, restore.
    arrived_via text DEFAULT 'interface'::text NOT NULL,
    PRIMARY KEY (card_id, revision),
    CONSTRAINT knowledge_card_revisions_card_fkey FOREIGN KEY (card_id, base_id)
        REFERENCES public.knowledge_cards(id, base_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_card_revisions_validity_check CHECK (published_until > published_from)
);

CREATE UNIQUE INDEX ux_knowledge_card_revisions_current
    ON public.knowledge_card_revisions (card_id) WHERE published_until IS NULL;
CREATE INDEX idx_knowledge_card_revisions_snapshot
    ON public.knowledge_card_revisions (base_id, published_from, published_until);

CREATE INDEX idx_knowledge_card_revisions_type
    ON public.knowledge_card_revisions (type_id) WHERE type_id IS NOT NULL;

-- The tags of a card and every branch its categories are in, for the filters of lists and
-- search: "Paints" finds what is in "Paints / Metal" too.
CREATE FUNCTION public.knowledge_card_labels(content jsonb) RETURNS text[]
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

CREATE INDEX idx_knowledge_card_revisions_labels
    ON public.knowledge_card_revisions USING gin (public.knowledge_card_labels(content_jsonb));

-- Kinds of links a company defined itself (ADR 0086 section 5). They belong to the account,
-- because a link may lead to another base.
CREATE TABLE public.knowledge_relation_kinds (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    -- Read from the card that has the link, and from the card it leads to. An empty second
    -- name means that the link reads the same from both.
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    reverse_name text DEFAULT ''::text NOT NULL CHECK (char_length(reverse_name) <= 200),
    -- What the link says. Assistants read it.
    meaning text DEFAULT ''::text NOT NULL CHECK (char_length(meaning) <= 2000),
    -- The card types it connects. Empty: any card.
    from_type_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    to_type_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    -- Existing links keep a hidden kind; new ones cannot have it.
    hidden boolean DEFAULT false NOT NULL,
    -- Grows with every change, so that a stale one is refused.
    revision integer DEFAULT 1 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL
);

CREATE UNIQUE INDEX ux_knowledge_relation_kinds_name
    ON public.knowledge_relation_kinds (account_id, lower(name));

-- Relations of the published cards: the source of truth the graph is built from. The kind
-- is a built-in one (applies_to, part_of, contradicts, related) or the ID of one above.
CREATE TABLE public.knowledge_relations (
    account_id uuid NOT NULL,
    source_card_id uuid NOT NULL,
    target_card_id uuid NOT NULL,
    kind text NOT NULL CONSTRAINT knowledge_relations_kind_check
        CHECK (kind ~ '^[a-z0-9_-]{1,64}$'::text),
    author text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (source_card_id, target_card_id, kind),
    CONSTRAINT knowledge_relations_source_fkey FOREIGN KEY (source_card_id, account_id)
        REFERENCES public.knowledge_cards(id, account_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_relations_target_fkey FOREIGN KEY (target_card_id, account_id)
        REFERENCES public.knowledge_cards(id, account_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_relations_self_check CHECK (source_card_id <> target_card_id)
);

CREATE INDEX idx_knowledge_relations_target ON public.knowledge_relations (target_card_id);

CREATE TABLE public.knowledge_drafts (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    base_id uuid NOT NULL,
    account_id uuid NOT NULL,
    status text DEFAULT 'open'::text NOT NULL CHECK (status = ANY (ARRAY[
        'open'::text, 'submitted'::text, 'returned'::text, 'published'::text, 'discarded'::text])),
    -- Grows with every save, so that a stale publication is refused. Only the latest
    -- content is kept.
    revision integer DEFAULT 1 NOT NULL,
    author text NOT NULL,
    arrived_via text DEFAULT 'interface'::text NOT NULL,
    -- The administrator's comment on a returned draft.
    comment text DEFAULT ''::text NOT NULL CHECK (char_length(comment) <= 2000),
    -- Repeating the save that created the draft returns the same draft.
    idempotency_key text CHECK (char_length(idempotency_key) BETWEEN 1 AND 200),
    -- What the draft proposes to add, such as a new kind of link, by sort. Nothing that
    -- depends on it is published until an administrator has decided.
    proposals_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CHECK (jsonb_typeof(proposals_jsonb) = 'object'::text),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    -- The records of another system its cards were made from, and those that are gone.
    sync_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CONSTRAINT knowledge_drafts_sync_check CHECK (jsonb_typeof(sync_jsonb) = 'object'::text),
    CONSTRAINT knowledge_drafts_base_fkey FOREIGN KEY (base_id, account_id)
        REFERENCES public.knowledge_bases(id, account_id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX ux_knowledge_drafts_idempotency
    ON public.knowledge_drafts (base_id, author, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX idx_knowledge_drafts_open
    ON public.knowledge_drafts (account_id, status, updated_at)
    WHERE status = ANY (ARRAY['open'::text, 'submitted'::text, 'returned'::text]);

CREATE TABLE public.knowledge_draft_cards (
    draft_id uuid NOT NULL REFERENCES public.knowledge_drafts(id) ON DELETE CASCADE,
    -- Not a foreign key: a new card gets its knowledge_cards row when published.
    card_id uuid NOT NULL,
    card_key text NOT NULL CHECK (char_length(card_key) BETWEEN 1 AND 200),
    -- The revision that was published when this row was made; 0 for none.
    base_revision integer DEFAULT 0 NOT NULL,
    owner_user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    content_jsonb jsonb NOT NULL CHECK (jsonb_typeof(content_jsonb) = 'object'::text),
    -- Not a foreign key either: the draft may only propose the type, under the ID it will have.
    type_id uuid,
    fields_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(fields_jsonb) = 'object'::text),
    standard_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(standard_jsonb) = 'object'::text),
    content_hash text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (draft_id, card_id),
    CONSTRAINT knowledge_draft_cards_key UNIQUE (draft_id, card_key)
);

CREATE INDEX idx_knowledge_draft_cards_card ON public.knowledge_draft_cards (card_id);
CREATE INDEX idx_knowledge_draft_cards_type
    ON public.knowledge_draft_cards (type_id) WHERE type_id IS NOT NULL;

-- The publication journal, separate from card history: numbers and IDs, no content.
CREATE TABLE public.knowledge_publications (
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    snapshot_seq bigint NOT NULL,
    kind text NOT NULL CHECK (kind = ANY (ARRAY[
        'publish'::text, 'unpublish'::text, 'restore'::text])),
    draft_id uuid,
    draft_revision integer,
    result_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(result_jsonb) = 'object'::text),
    actor text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (base_id, snapshot_seq)
);

CREATE UNIQUE INDEX ux_knowledge_publications_draft
    ON public.knowledge_publications (draft_id) WHERE draft_id IS NOT NULL;

-- An exact list being paged: it keeps the revisions of its snapshot from cleanup.
CREATE TABLE public.knowledge_list_snapshots (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    snapshot_seq bigint NOT NULL,
    actor text NOT NULL,
    query_hash text NOT NULL,
    expires_at timestamp with time zone NOT NULL
);

CREATE INDEX idx_knowledge_list_snapshots_base ON public.knowledge_list_snapshots (base_id, expires_at);
CREATE INDEX idx_knowledge_list_snapshots_expiry ON public.knowledge_list_snapshots (expires_at);

-- What was erased, by ID: a card, a file or, without either, the whole base. Applied again
-- after a backup is restored, so there is no foreign key: what was erased is gone.
CREATE TABLE public.knowledge_erasures (
    base_id uuid NOT NULL,
    card_id uuid,
    account_id uuid NOT NULL,
    erased_by text DEFAULT ''::text NOT NULL,
    erased_at timestamp with time zone DEFAULT now() NOT NULL,
    file_id uuid
);

CREATE UNIQUE INDEX ux_knowledge_erasures_target
    ON public.knowledge_erasures (
        base_id,
        COALESCE(card_id, '00000000-0000-0000-0000-000000000000'::uuid),
        COALESCE(file_id, '00000000-0000-0000-0000-000000000000'::uuid));

-- The searchable text of the published revision of each card, cut into passages.
-- Written with the publication; the vector is added later, in the background.
CREATE TABLE public.knowledge_passages (
    card_id uuid NOT NULL,
    revision integer NOT NULL,
    ordinal integer NOT NULL,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    heading text DEFAULT ''::text NOT NULL,
    body text NOT NULL,
    -- Word forms in the base's language, and exact words without diacritics.
    words_language tsvector NOT NULL,
    words_plain tsvector NOT NULL,
    embedding_input_hash text NOT NULL,
    embedding public.vector(1536),
    -- Background indexing: when to try next, and how often it failed.
    embedding_attempts integer DEFAULT 0 NOT NULL,
    embedding_retry_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (card_id, ordinal),
    CONSTRAINT knowledge_passages_revision_fkey FOREIGN KEY (card_id, revision)
        REFERENCES public.knowledge_card_revisions(card_id, revision) ON DELETE CASCADE
);

-- Both forms of the words in one index, so that PostgreSQL finds the passages with several
-- words of a question without reading those with only one.
CREATE INDEX idx_knowledge_passages_words
    ON public.knowledge_passages USING gin ((words_language || words_plain));
CREATE INDEX idx_knowledge_passages_embedding
    ON public.knowledge_passages USING hnsw (embedding public.vector_cosine_ops);
CREATE INDEX idx_knowledge_passages_base ON public.knowledge_passages (base_id);
CREATE INDEX idx_knowledge_passages_unindexed
    ON public.knowledge_passages (embedding_retry_at) WHERE embedding IS NULL;

-- The words a base uses. A misspelt word is compared with these and not with every text.
CREATE TABLE public.knowledge_words (
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    word text NOT NULL,
    PRIMARY KEY (base_id, word)
);

CREATE INDEX idx_knowledge_words_similar
    ON public.knowledge_words USING gin (word public.gin_trgm_ops);

-- A reader's report that a published card is wrong.
CREATE TABLE public.knowledge_card_reports (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    revision integer NOT NULL,
    message text NOT NULL CHECK (char_length(btrim(message)) BETWEEN 1 AND 2000),
    reported_by text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by text
);

CREATE INDEX idx_knowledge_card_reports_open
    ON public.knowledge_card_reports (card_id) WHERE resolved_at IS NULL;

-- Questions the bases did not answer, for administrators. Deleted after 30 days.
CREATE TABLE public.knowledge_unanswered (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    question_hash text NOT NULL,
    question text NOT NULL CHECK (char_length(question) <= 500),
    times integer DEFAULT 1 NOT NULL,
    last_asked_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (account_id, question_hash)
);

CREATE INDEX idx_knowledge_unanswered_recent
    ON public.knowledge_unanswered (account_id, last_asked_at DESC);

-- The versions of a saved dataset query (ADR 0086 section 16). A version never changes; only
-- its approval and the checked revisions of its knowledge cards are recorded later. Queries
-- installed with an extension have no rows here: their extension release is their version.
CREATE TABLE public.dataset_query_versions (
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

-- Identifiers only. With a wrong card in hand, an administrator finds the runs that read it.
CREATE TABLE public.knowledge_run_cards (
    job_id uuid NOT NULL REFERENCES public.jobs(id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    step_id text NOT NULL,
    action text NOT NULL,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    revision integer NOT NULL CHECK (revision > 0),
    used_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (job_id, step_id, card_id, revision, action)
);

CREATE INDEX idx_knowledge_run_cards_card
    ON public.knowledge_run_cards (card_id, used_at DESC);
CREATE INDEX idx_knowledge_run_cards_base
    ON public.knowledge_run_cards (base_id);

-- Runs that read knowledge themselves or through a workflow they invoked. Nothing of them
-- goes into the memory of agents.
CREATE TABLE public.knowledge_runs (
    job_id uuid PRIMARY KEY REFERENCES public.jobs(id) ON DELETE CASCADE
);

-- The original files of a knowledge base and their versions (ADR 0086 sections 5 and 6).

-- Every object in the file storage, written before its upload and deleted after the storage
-- confirmed the removal. An object without a version is not needed any more, so files are
-- never searched for in the storage. No foreign keys: the row outlives its base.
CREATE TABLE public.knowledge_file_objects (
    artifact_id text PRIMARY KEY,
    account_id uuid NOT NULL,
    base_id uuid NOT NULL,
    -- Set when its version is deleted. Without a version and without this, an upload is
    -- going on or was interrupted.
    removing boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE TABLE public.knowledge_files (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 255),
    -- A file may hold more than its cards, such as a purchase price.
    admins_only boolean DEFAULT false NOT NULL,
    latest_version integer DEFAULT 1 NOT NULL CHECK (latest_version > 0),
    created_by text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    -- Who sent the same content again: they have the document, so they may name it on a card.
    sent_by text[] DEFAULT '{}'::text[] NOT NULL
);

CREATE INDEX idx_knowledge_files_base ON public.knowledge_files (base_id, name);

CREATE TABLE public.knowledge_file_versions (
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
CREATE TABLE public.knowledge_file_uses (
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

CREATE UNIQUE INDEX ux_knowledge_file_uses_revision
    ON public.knowledge_file_uses (file_id, version, card_id, revision) WHERE revision IS NOT NULL;
CREATE UNIQUE INDEX ux_knowledge_file_uses_draft
    ON public.knowledge_file_uses (file_id, version, draft_id, card_id) WHERE draft_id IS NOT NULL;
CREATE INDEX idx_knowledge_file_uses_card
    ON public.knowledge_file_uses (card_id, revision);
CREATE INDEX idx_knowledge_file_uses_draft
    ON public.knowledge_file_uses (draft_id, card_id) WHERE draft_id IS NOT NULL;

-- Links an assistant opens one file with, once and within minutes. Only a hash is kept.
CREATE TABLE public.knowledge_file_links (
    token_hash text PRIMARY KEY,
    file_id uuid NOT NULL,
    version integer NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT knowledge_file_links_version_fkey
        FOREIGN KEY (file_id, version)
        REFERENCES public.knowledge_file_versions(file_id, version) ON DELETE CASCADE
);

-- What a workflow filled from another system (ADR 0086 section 12): the record of the source,
-- a hash of its row and the card made from it. A record without a card is a file whose rows
-- are records of their own.
CREATE TABLE public.knowledge_sync_records (
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    workflow_id text NOT NULL,
    sync_set text NOT NULL CHECK (char_length(sync_set) BETWEEN 1 AND 500),
    record_key text NOT NULL CHECK (char_length(record_key) BETWEEN 1 AND 500),
    source_hash text NOT NULL,
    card_id uuid REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    -- Only a card this set created is unpublished with its record.
    owned boolean DEFAULT true NOT NULL,
    -- The card was unpublished because the record was gone, not by a person.
    gone_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    -- For a file: the set of its rows. When the file is gone, another may continue their cards.
    rows_set text,
    PRIMARY KEY (base_id, workflow_id, sync_set, record_key)
);

CREATE UNIQUE INDEX ux_knowledge_sync_records_card
    ON public.knowledge_sync_records (card_id) WHERE card_id IS NOT NULL;

-- Links that follow from data (ADR 0086 section 10): counted by a query of the company or by
-- an assistant, with a strength and a number of cases. A set is replaced as a whole and never
-- touches the links people wrote, which are in knowledge_relations.
CREATE TABLE public.knowledge_computed_sets (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    -- The base of the first card of every pair, and of the second.
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    to_base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    kind text NOT NULL,
    -- workflow:<id>, or assistant.
    source text NOT NULL,
    -- What an assistant sent waits until an administrator confirms it.
    status text DEFAULT 'active'::text NOT NULL CHECK (status IN ('active', 'waiting')),
    author text NOT NULL,
    -- How it was counted, in the words of whoever sent it.
    note text DEFAULT ''::text NOT NULL CHECK (char_length(note) <= 2000),
    counts_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL
        CHECK (jsonb_typeof(counts_jsonb) = 'object'::text),
    calculated_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE UNIQUE INDEX ux_knowledge_computed_sets_active
    ON public.knowledge_computed_sets (base_id, to_base_id, kind, source) WHERE status = 'active';
CREATE UNIQUE INDEX ux_knowledge_computed_sets_waiting
    ON public.knowledge_computed_sets (base_id, to_base_id, kind, author)
    WHERE status = 'waiting';
CREATE INDEX idx_knowledge_computed_sets_account
    ON public.knowledge_computed_sets (account_id, status);

CREATE TABLE public.knowledge_computed_links (
    set_id uuid NOT NULL REFERENCES public.knowledge_computed_sets(id) ON DELETE CASCADE,
    source_card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    target_card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    strength double precision NOT NULL,
    cases integer NOT NULL CHECK (cases > 0),
    PRIMARY KEY (set_id, source_card_id, target_card_id),
    CHECK (source_card_id <> target_card_id)
);

CREATE INDEX idx_knowledge_computed_links_source
    ON public.knowledge_computed_links (source_card_id);
CREATE INDEX idx_knowledge_computed_links_target
    ON public.knowledge_computed_links (target_card_id);

-- What a draft knows about the file it was filled from. The file itself is not kept: its good
-- lines are cards of the draft, and only what is wrong with the others stays here.
CREATE TABLE public.knowledge_batches (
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
CREATE TABLE public.knowledge_upload_links (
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

-- Keys of the company's websites (ADR 0086 §2). A key is a service account of its own, and
-- it reads only the bases named here.
CREATE TABLE public.knowledge_sites (
    service_account_id uuid PRIMARY KEY REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    -- What the key asked in the minute that began at minute_from: all requests, and the
    -- questions that went to the embedding provider.
    minute_from timestamp with time zone DEFAULT now() NOT NULL,
    requests integer DEFAULT 0 NOT NULL,
    questions integer DEFAULT 0 NOT NULL,
    -- For a system that only employees use, such as a CRM: it may open closed bases.
    internal boolean DEFAULT false NOT NULL
);

CREATE INDEX idx_knowledge_sites_account ON public.knowledge_sites (account_id);

CREATE TABLE public.knowledge_site_bases (
    site_id uuid NOT NULL REFERENCES public.knowledge_sites(service_account_id) ON DELETE CASCADE,
    base_id uuid NOT NULL,
    account_id uuid NOT NULL,
    PRIMARY KEY (site_id, base_id),
    CONSTRAINT knowledge_site_bases_base_fkey FOREIGN KEY (base_id, account_id)
        REFERENCES public.knowledge_bases(id, account_id) ON DELETE CASCADE
);

CREATE INDEX idx_knowledge_site_bases_base ON public.knowledge_site_bases (base_id);
