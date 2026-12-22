-- Migration: knowledge_in_workflows
-- transaction: true

-- Knowledge bases in workflows (ADR 0086 sections 3 and 12): the step kind, and which
-- cards a run used.
ALTER TABLE public.registry_workflow_steps
    DROP CONSTRAINT IF EXISTS registry_workflow_steps_step_kind_check;
ALTER TABLE public.registry_workflow_steps
    ADD CONSTRAINT registry_workflow_steps_step_kind_check CHECK ((step_kind = ANY (ARRAY['agent'::text, 'connector'::text, 'invoke_workflow'::text, 'if'::text, 'switch'::text, 'stop_success'::text, 'stop_fail'::text, 'set_variable'::text, 'batch'::text, 'break'::text, 'continue'::text, 'collect'::text, 'http_request'::text, 'dataset_query'::text, 'transform'::text, 'tabular_feed'::text, 'knowledge_base'::text, 'file_from_base64'::text, 'template'::text, 'approval'::text, 'wait'::text])));

-- Identifiers only. With a wrong card in hand, an administrator finds the runs that read it.
CREATE TABLE IF NOT EXISTS public.knowledge_run_cards (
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

CREATE INDEX IF NOT EXISTS idx_knowledge_run_cards_card
    ON public.knowledge_run_cards (card_id, used_at DESC);
CREATE INDEX IF NOT EXISTS idx_knowledge_run_cards_base
    ON public.knowledge_run_cards (base_id);

-- Runs that read knowledge themselves or through a workflow they invoked. Nothing of them
-- goes into the memory of agents.
CREATE TABLE IF NOT EXISTS public.knowledge_runs (
    job_id uuid PRIMARY KEY REFERENCES public.jobs(id) ON DELETE CASCADE
);
