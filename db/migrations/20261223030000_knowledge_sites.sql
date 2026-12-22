-- Keys of the company's websites (ADR 0086 §2). A key is a service account of its own, and
-- it reads only the bases named here.
CREATE TABLE IF NOT EXISTS public.knowledge_sites (
    service_account_id uuid PRIMARY KEY REFERENCES public.service_accounts(id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    -- What the key asked in the minute that began at minute_from: all requests, and the
    -- questions that went to the embedding provider.
    minute_from timestamp with time zone DEFAULT now() NOT NULL,
    requests integer DEFAULT 0 NOT NULL,
    questions integer DEFAULT 0 NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_knowledge_sites_account ON public.knowledge_sites (account_id);

CREATE TABLE IF NOT EXISTS public.knowledge_site_bases (
    site_id uuid NOT NULL REFERENCES public.knowledge_sites(service_account_id) ON DELETE CASCADE,
    base_id uuid NOT NULL,
    account_id uuid NOT NULL,
    PRIMARY KEY (site_id, base_id),
    CONSTRAINT knowledge_site_bases_base_fkey FOREIGN KEY (base_id, account_id)
        REFERENCES public.knowledge_bases(id, account_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_knowledge_site_bases_base ON public.knowledge_site_bases (base_id);
