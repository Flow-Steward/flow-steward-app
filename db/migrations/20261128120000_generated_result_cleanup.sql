CREATE TABLE IF NOT EXISTS public.generated_result_cleanup_intents (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    artifact_id text NOT NULL,
    job_id uuid NOT NULL,
    project_id uuid NOT NULL,
    object_key text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    confirmation text NOT NULL CHECK (confirmation ~ '^[0-9a-f]{64}$'),
    requested_at timestamp with time zone NOT NULL DEFAULT now(),
    completed_at timestamp with time zone,
    PRIMARY KEY (account_id, artifact_id)
);
