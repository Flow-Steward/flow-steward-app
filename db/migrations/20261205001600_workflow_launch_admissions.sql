CREATE TABLE IF NOT EXISTS public.workflow_launch_admissions (
    job_id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    accepted_at timestamp with time zone NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_workflow_launch_admissions_account_time
    ON public.workflow_launch_admissions (account_id, accepted_at DESC);

CREATE INDEX IF NOT EXISTS idx_jobs_account_pending_launches
    ON public.jobs (account_id, task_source)
    WHERE status IN ('pending', 'queued')
        AND NULLIF(worker_id, '') IS NULL
        AND deleted_at IS NULL;
