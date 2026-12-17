-- Migration: run_credential_erasure
-- transaction: true

-- Marks a launch whose envelope holds a connection credential supplied with the
-- run, so the control process erases it once the run has ended (ADR 0083). The
-- partial index holds only the launches still waiting for that.
ALTER TABLE ONLY public.job_dispatch_outbox
    ADD COLUMN IF NOT EXISTS holds_run_credential boolean DEFAULT false NOT NULL;

CREATE INDEX IF NOT EXISTS idx_job_dispatch_outbox_run_credential
    ON public.job_dispatch_outbox USING btree (updated_at) WHERE holds_run_credential;
