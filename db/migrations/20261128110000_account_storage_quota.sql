CREATE TABLE IF NOT EXISTS public.account_storage_inventory (
    account_id uuid PRIMARY KEY REFERENCES public.accounts(id) ON DELETE CASCADE,
    reconciled_at timestamp with time zone NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.account_storage_objects (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    storage_key text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    state text NOT NULL CHECK (state IN ('reserved', 'committed', 'closed')),
    PRIMARY KEY (account_id, storage_key),
    UNIQUE (storage_key),
    CHECK (octet_length(storage_key) BETWEEN 1 AND 1024)
);

CREATE INDEX IF NOT EXISTS idx_account_storage_objects_active
    ON public.account_storage_objects (account_id, state) INCLUDE (size_bytes)
    WHERE state IN ('reserved', 'committed');
