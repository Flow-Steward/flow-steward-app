-- Migration: place_roles_without_extension_details
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Reading an installed extension's details (extensions.read) acts on the whole
-- account: an installed extension is the account's, not one project's, and no route
-- reads it in a place. It is no longer a place-level permission (ADR 0076 section
-- 8c), so a place role (a role of an account, never a system role) cannot hold it.
-- A place role saved before kept it in role_permissions; Core already ignored it
-- there, and saving such a role again would be refused. Remove it so every stored
-- place role holds only what a place can hold. System roles keep it.
--
-- Data only; db/schema/ does not change. Safe to run again: a second run deletes
-- nothing.

DELETE FROM public.role_permissions AS rp
 USING public.roles AS r
 WHERE rp.role_id = r.id
   AND r.account_id IS NOT NULL
   AND NOT r.is_system
   AND rp.permission_key = 'extensions.read';
