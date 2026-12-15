-- Migration: workflow_places_lock
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- The places of a workflow (ADR 0076 section 8c): the projects it is linked to. A
-- person limited to places may change a workflow through a role of a place only while
-- every one of those projects is theirs, checked under a transaction advisory lock on
-- the workflow. A link that becomes live (a new one, or a deleted one brought back)
-- takes the same lock first, so a new place is added only before that check or after
-- the change commits. The lock is tried for about five seconds, then the link fails
-- closed (SQLSTATE 55P03). Removing a link takes no lock: it only narrows.
--
-- It also makes catalog_secrets.project_id the owning project of a project's own
-- stored secret, with a foreign key to the project (see the block below).
--
-- Every statement is safe to run again. The DDL is the end of
-- db/schema/001_schema_part_12.sql.

CREATE OR REPLACE FUNCTION public.project_workflows_lock_places() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    attempts integer := 0;
BEGIN
    IF NEW.deleted_at IS NOT NULL THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE'
       AND OLD.deleted_at IS NULL
       AND OLD.project_id = NEW.project_id
       AND OLD.workflow_id = NEW.workflow_id
       AND OLD.account_id IS NOT DISTINCT FROM NEW.account_id THEN
        RETURN NEW;
    END IF;
    WHILE NOT pg_try_advisory_xact_lock(
        hashtext('flow-steward:workflow-places'),
        hashtext(COALESCE(NEW.account_id::text, '') || '/' || NEW.workflow_id)
    ) LOOP
        attempts := attempts + 1;
        IF attempts > 100 THEN
            RAISE EXCEPTION 'workflow % is being changed in its places; try again', NEW.workflow_id
                USING ERRCODE = '55P03';
        END IF;
        PERFORM pg_sleep(0.05);
    END LOOP;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_project_workflows_places_lock ON public.project_workflows;
CREATE TRIGGER trg_project_workflows_places_lock
    BEFORE INSERT OR UPDATE ON public.project_workflows
    FOR EACH ROW EXECUTE FUNCTION public.project_workflows_lock_places();

-- A project's own stored secrets (ADR 0076 section 8c): catalog_secrets.project_id
-- names the project that owns a secret; NULL is a secret of the whole company. Only
-- a project of the secret's own account may own it. A trashed project keeps its
-- secrets (nobody reaches them through a role of the place until it is restored).
-- Deleting the project for good hands each of its secrets to the company instead of
-- deleting it: a secret may be bound outside the project, and its value stays where
-- the existing secret-delete rules can remove it with every place it is used. A
-- project id that names no project of the account is cleared first, which only
-- narrows who may change the secret.
UPDATE public.catalog_secrets AS s
   SET project_id = NULL
 WHERE s.project_id IS NOT NULL
   AND NOT EXISTS (
       SELECT 1 FROM public.projects AS p
        WHERE p.id = s.project_id AND p.account_id = s.account_id
   );

ALTER TABLE ONLY public.catalog_secrets
    DROP CONSTRAINT IF EXISTS catalog_secrets_project_account_fkey;
ALTER TABLE ONLY public.catalog_secrets
    ADD CONSTRAINT catalog_secrets_project_account_fkey FOREIGN KEY (project_id, account_id)
        REFERENCES public.projects(id, account_id) ON DELETE SET NULL (project_id);

CREATE INDEX IF NOT EXISTS idx_catalog_secrets_project
    ON public.catalog_secrets USING btree (project_id, account_id)
    WHERE (project_id IS NOT NULL);
