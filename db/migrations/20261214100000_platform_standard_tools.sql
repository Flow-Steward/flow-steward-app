-- Migration: platform_standard_tools
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- The shipped Standard Tools are platform objects (ADR 0084, section 9). They were
-- stored as system rows owned by the installation account, so no other account
-- could see or use them in its workflows. A row without an account is a platform
-- object every account reads and uses; only the installation account changes it.
--
-- Only the shipped ids are changed, and only while they are still the shipped
-- system rows of the installation account (no project, no extension install). A
-- tool of any other account, or one an operator moved, is left as it is. The
-- statement changes no schema, deletes no row, and is a no-op on a fresh
-- installation (the seed writes these rows without an account) and on a second run.
--
-- Rollback: set account_id back to '00000000-0000-0000-0000-000000000002' for the
-- same ids where account_id IS NULL and scope_kind = 'system', and remove the
-- migration's ledger row from platform_schema_migrations together with that change.

UPDATE public.registry_tools
   SET account_id = NULL
 WHERE tool_id IN (
           'std.array',
           'std.boolean',
           'std.date',
           'std.json',
           'std.money',
           'std.numbers',
           'std.text'
       )
   AND account_id = '00000000-0000-0000-0000-000000000002'::uuid
   AND COALESCE(scope_kind, 'system') = 'system'
   AND project_id IS NULL
   AND source_install_id IS NULL;
