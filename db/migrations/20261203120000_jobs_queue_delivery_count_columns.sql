-- Migration: jobs_queue_delivery_count_columns
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Queue-delivery counts without reading jobs.meta. The two stored generated
-- columns and the partial index are the ones db/schema/001_schema_part_12.sql
-- declares on public.jobs, with IF NOT EXISTS added: a fresh installation (which
-- already has them) is unchanged, and an upgraded one gets the same objects.
--
-- Adding a stored generated column rewrites public.jobs once, under an ACCESS
-- EXCLUSIVE lock, and reads every jobs.meta value. The upgrade runs in a
-- maintenance window, so the lock waits for no live traffic.
ALTER TABLE ONLY public.jobs
    ADD COLUMN IF NOT EXISTS meta_queue_delivery_state text
        GENERATED ALWAYS AS (((meta -> 'queue_delivery'::text) ->> 'state'::text)) STORED;
ALTER TABLE ONLY public.jobs
    ADD COLUMN IF NOT EXISTS meta_queue_delivery_succeeded text
        GENERATED ALWAYS AS (((meta -> 'queue_delivery'::text) ->> 'delivery_succeeded'::text)) STORED;

CREATE INDEX IF NOT EXISTS idx_jobs_queue_delivery_counts ON public.jobs USING btree (project_id)
    WHERE ((deleted_at IS NULL) AND (
        (lower(status) = 'pending'::text)
        OR (meta_queue_delivery_state = 'retrying_delivery'::text)
        OR ((meta_queue_delivery_state = 'dead_lettered'::text) AND (acknowledged_at IS NULL))
        OR ((meta_queue_delivery_succeeded = 'true'::text) AND (acknowledged_at IS NULL)
            AND (lower(status) = ANY (ARRAY['failed'::text, 'max_iterations'::text, 'retryable_interrupted_step'::text])))));
