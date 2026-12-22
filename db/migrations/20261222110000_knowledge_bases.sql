-- Migration: knowledge_bases
-- transaction: true

-- Company knowledge bases (ADR 0086): the baseline objects of
-- db/schema/001_schema_part_13.sql with IF NOT EXISTS, so that a fresh installation,
-- which already has them, is unchanged. No existing data is touched.

CREATE TABLE IF NOT EXISTS public.knowledge_bases (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    description text DEFAULT ''::text NOT NULL CHECK (char_length(description) <= 2000),
    language text DEFAULT 'en'::text NOT NULL CHECK (language ~ '^[a-z]{2}$'::text),
    -- Who is responsible for the content. Grants no permission.
    owner_user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    audience text DEFAULT 'administrators'::text NOT NULL
        CHECK (audience = ANY (ARRAY['all_employees'::text, 'operators'::text, 'administrators'::text])),
    -- Stored for workflow access (ADR 0086 section 3); nothing reads them yet.
    workflow_read boolean DEFAULT false NOT NULL,
    workflow_update boolean DEFAULT false NOT NULL,
    status text DEFAULT 'active'::text NOT NULL
        CHECK (status = ANY (ARRAY['active'::text, 'archived'::text])),
    origin text DEFAULT 'company'::text NOT NULL
        CHECK (origin = ANY (ARRAY['company'::text, 'publisher'::text])),
    read_only boolean DEFAULT false NOT NULL,
    -- The number of the last publication; see knowledge_card_revisions.
    snapshot_seq bigint DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL,
    CONSTRAINT knowledge_bases_id_account_key UNIQUE (id, account_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_bases_account ON public.knowledge_bases (account_id, status, audience);

-- One card. It exists from its first publication; a card nobody published yet lives
-- only in its draft, under the ID it will have here.
CREATE TABLE IF NOT EXISTS public.knowledge_cards (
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
    CONSTRAINT knowledge_cards_base_fkey FOREIGN KEY (base_id, account_id)
        REFERENCES public.knowledge_bases(id, account_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_cards_base_card_key UNIQUE (base_id, card_key),
    CONSTRAINT knowledge_cards_id_account_key UNIQUE (id, account_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_cards_owner ON public.knowledge_cards (account_id, owner_user_id);

-- Published revisions only. A revision is valid from published_from up to, not
-- including, published_until, both numbers of the base's snapshot_seq.
CREATE TABLE IF NOT EXISTS public.knowledge_card_revisions (
    card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    revision integer NOT NULL CHECK (revision > 0),
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    content_jsonb jsonb NOT NULL CHECK (jsonb_typeof(content_jsonb) = 'object'::text),
    -- Custom fields and the fields of the system description standard, kept apart so
    -- that equal keys do not conflict. Not shown in the interface yet.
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
    PRIMARY KEY (card_id, revision)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_card_revisions_current
    ON public.knowledge_card_revisions (card_id) WHERE published_until IS NULL;
CREATE INDEX IF NOT EXISTS idx_knowledge_card_revisions_snapshot
    ON public.knowledge_card_revisions (base_id, published_from, published_until);

-- Relations of the published cards: the source of truth the graph is built from.
CREATE TABLE IF NOT EXISTS public.knowledge_relations (
    account_id uuid NOT NULL,
    source_card_id uuid NOT NULL,
    target_card_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind = ANY (ARRAY[
        'applies_to'::text, 'part_of'::text, 'contradicts'::text, 'related'::text])),
    author text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (source_card_id, target_card_id, kind),
    CONSTRAINT knowledge_relations_source_fkey FOREIGN KEY (source_card_id, account_id)
        REFERENCES public.knowledge_cards(id, account_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_relations_target_fkey FOREIGN KEY (target_card_id, account_id)
        REFERENCES public.knowledge_cards(id, account_id) ON DELETE CASCADE,
    CONSTRAINT knowledge_relations_self_check CHECK (source_card_id <> target_card_id)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_relations_target ON public.knowledge_relations (target_card_id);

CREATE TABLE IF NOT EXISTS public.knowledge_drafts (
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
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT knowledge_drafts_base_fkey FOREIGN KEY (base_id, account_id)
        REFERENCES public.knowledge_bases(id, account_id) ON DELETE CASCADE
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_drafts_idempotency
    ON public.knowledge_drafts (base_id, author, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_knowledge_drafts_open
    ON public.knowledge_drafts (account_id, status, updated_at)
    WHERE status = ANY (ARRAY['open'::text, 'submitted'::text, 'returned'::text]);

CREATE TABLE IF NOT EXISTS public.knowledge_draft_cards (
    draft_id uuid NOT NULL REFERENCES public.knowledge_drafts(id) ON DELETE CASCADE,
    -- Not a foreign key: a new card gets its knowledge_cards row when published.
    card_id uuid NOT NULL,
    card_key text NOT NULL CHECK (char_length(card_key) BETWEEN 1 AND 200),
    -- The revision that was published when this row was made; 0 for none.
    base_revision integer DEFAULT 0 NOT NULL,
    owner_user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    content_jsonb jsonb NOT NULL CHECK (jsonb_typeof(content_jsonb) = 'object'::text),
    fields_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(fields_jsonb) = 'object'::text),
    standard_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(standard_jsonb) = 'object'::text),
    content_hash text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (draft_id, card_id),
    CONSTRAINT knowledge_draft_cards_key UNIQUE (draft_id, card_key)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_draft_cards_card ON public.knowledge_draft_cards (card_id);

-- The publication journal, separate from card history: numbers and IDs, no content.
CREATE TABLE IF NOT EXISTS public.knowledge_publications (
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

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_publications_draft
    ON public.knowledge_publications (draft_id) WHERE draft_id IS NOT NULL;

-- An exact list being paged: it keeps the revisions of its snapshot from cleanup.
CREATE TABLE IF NOT EXISTS public.knowledge_list_snapshots (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    base_id uuid NOT NULL REFERENCES public.knowledge_bases(id) ON DELETE CASCADE,
    snapshot_seq bigint NOT NULL,
    actor text NOT NULL,
    query_hash text NOT NULL,
    expires_at timestamp with time zone NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_knowledge_list_snapshots_base ON public.knowledge_list_snapshots (base_id, expires_at);
CREATE INDEX IF NOT EXISTS idx_knowledge_list_snapshots_expiry ON public.knowledge_list_snapshots (expires_at);

-- What was erased, by ID. Applied again after a backup is restored, so there is no
-- foreign key: the erased base or card is gone.
CREATE TABLE IF NOT EXISTS public.knowledge_erasures (
    base_id uuid NOT NULL,
    card_id uuid,
    account_id uuid NOT NULL,
    erased_by text DEFAULT ''::text NOT NULL,
    erased_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_knowledge_erasures_target
    ON public.knowledge_erasures (base_id, COALESCE(card_id, '00000000-0000-0000-0000-000000000000'::uuid));

-- The searchable text of the published revision of each card, cut into passages.
-- Written with the publication; the vector is added later, in the background.
CREATE TABLE IF NOT EXISTS public.knowledge_passages (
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

CREATE INDEX IF NOT EXISTS idx_knowledge_passages_words_language ON public.knowledge_passages USING gin (words_language);
CREATE INDEX IF NOT EXISTS idx_knowledge_passages_words_plain ON public.knowledge_passages USING gin (words_plain);
CREATE INDEX IF NOT EXISTS idx_knowledge_passages_body_trgm ON public.knowledge_passages USING gin (body public.gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_knowledge_passages_embedding
    ON public.knowledge_passages USING hnsw (embedding public.vector_cosine_ops);
CREATE INDEX IF NOT EXISTS idx_knowledge_passages_base ON public.knowledge_passages (base_id);
CREATE INDEX IF NOT EXISTS idx_knowledge_passages_unindexed
    ON public.knowledge_passages (embedding_retry_at) WHERE embedding IS NULL;

-- A reader's report that a published card is wrong.
CREATE TABLE IF NOT EXISTS public.knowledge_card_reports (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    card_id uuid NOT NULL REFERENCES public.knowledge_cards(id) ON DELETE CASCADE,
    revision integer NOT NULL,
    message text NOT NULL CHECK (char_length(btrim(message)) BETWEEN 1 AND 2000),
    reported_by text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    resolved_at timestamp with time zone,
    resolved_by text
);

CREATE INDEX IF NOT EXISTS idx_knowledge_card_reports_open
    ON public.knowledge_card_reports (card_id) WHERE resolved_at IS NULL;

-- Questions the bases did not answer, for administrators. Deleted after 30 days.
CREATE TABLE IF NOT EXISTS public.knowledge_unanswered (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    question_hash text NOT NULL,
    question text NOT NULL CHECK (char_length(question) <= 500),
    times integer DEFAULT 1 NOT NULL,
    last_asked_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (account_id, question_hash)
);

CREATE INDEX IF NOT EXISTS idx_knowledge_unanswered_recent
    ON public.knowledge_unanswered (account_id, last_asked_at DESC);
