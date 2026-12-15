-- Each accepted restart or retry consumes its own launch-rate entry.
ALTER TABLE public.workflow_launch_admissions
    ADD COLUMN IF NOT EXISTS id uuid DEFAULT gen_random_uuid() NOT NULL;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
          FROM pg_constraint
         WHERE conrelid = 'public.workflow_launch_admissions'::regclass
           AND contype = 'p'
           AND pg_get_constraintdef(oid) = 'PRIMARY KEY (job_id)'
    ) THEN
        ALTER TABLE public.workflow_launch_admissions
            DROP CONSTRAINT workflow_launch_admissions_pkey,
            ADD PRIMARY KEY (id);
    END IF;
END $$;
