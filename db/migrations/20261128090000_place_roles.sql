-- Migration: place_roles
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Place roles (ADR 0076 section 8c). A place role is a named set of place-level
-- permissions that belongs to one account: roles.account_id names the account, and
-- role_permissions holds its keys. System roles keep account_id NULL and are never a
-- place role. A place role is held only through a grant on a place (a workspace, a
-- project or a workflow) or through the role a scope limit gives the whole account
-- (scoped_role_users.account_role_id); it is never a membership role. Removing the
-- account removes its place roles; removing a place role removes its grants and
-- clears a whole-account role that named it, which only narrows access.
--
-- Every statement is safe to run again. The DDL is the end of
-- db/schema/001_schema_part_12.sql.

ALTER TABLE ONLY public.roles
    ADD COLUMN IF NOT EXISTS account_id uuid;

ALTER TABLE ONLY public.roles
    DROP CONSTRAINT IF EXISTS roles_account_id_fkey;
ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_account_id_fkey FOREIGN KEY (account_id)
        REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.roles
    DROP CONSTRAINT IF EXISTS roles_place_role_not_system_check;
ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_place_role_not_system_check
        CHECK ((account_id IS NULL) OR (NOT is_system));

CREATE UNIQUE INDEX IF NOT EXISTS ux_roles_account_label
    ON public.roles USING btree (account_id, lower(label))
    WHERE (account_id IS NOT NULL);

ALTER TABLE ONLY public.scoped_role_users
    ADD COLUMN IF NOT EXISTS account_role_id uuid;

ALTER TABLE ONLY public.scoped_role_users
    DROP CONSTRAINT IF EXISTS scoped_role_users_account_role_id_fkey;
ALTER TABLE ONLY public.scoped_role_users
    ADD CONSTRAINT scoped_role_users_account_role_id_fkey FOREIGN KEY (account_role_id)
        REFERENCES public.roles(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_scoped_role_users_account_role
    ON public.scoped_role_users USING btree (account_role_id)
    WHERE (account_role_id IS NOT NULL);
