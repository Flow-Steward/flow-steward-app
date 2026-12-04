-- Migration: jobs_resume_claim_and_attention_order
-- transaction: true

-- Project the fields used before a resume worker reserves a job. The generated
-- expression passes the resume object once, including when it contains a large
-- execution snapshot. The claim object has only the eight scalar fields.
CREATE OR REPLACE FUNCTION public.job_workflow_resume_claim_fields(resume jsonb)
RETURNS jsonb
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
SET search_path = pg_catalog
AS $$
    SELECT jsonb_object(ARRAY[
        'state', resume ->> 'state',
        'revision', resume ->> 'revision',
        'retry_not_before', resume ->> 'retry_not_before',
        'lease_expires_at', resume ->> 'lease_expires_at',
        'finalizer_token', resume ->> 'finalizer_token',
        'finalizer_expires_at', resume ->> 'finalizer_expires_at',
        'publish_token', resume ->> 'publish_token',
        'publish_lease_expires_at', resume ->> 'publish_lease_expires_at'
    ]);
$$;

-- Add both stored columns in one ALTER so this migration needs one table rewrite.
ALTER TABLE ONLY public.jobs
    ADD COLUMN IF NOT EXISTS meta_workflow_resume_claim jsonb
        GENERATED ALWAYS AS (public.job_workflow_resume_claim_fields(meta -> 'workflow_resume')) STORED,
    ADD COLUMN IF NOT EXISTS meta_queue_delivery_dead_lettered_at text
        GENERATED ALWAYS AS ((meta -> 'queue_delivery') ->> 'dead_lettered_at') STORED;
