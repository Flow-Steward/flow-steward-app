-- Migration: default_workspace_per_account
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Every account starts with one workspace, as the installation's own account does:
-- a project always lives in a workspace. New accounts get it when they are created;
-- this gives the same workspace to accounts created before that. Only accounts that
-- have no workspace with the key 'default' get one. The statement changes no schema,
-- deletes no row, and is a no-op on a second run.

INSERT INTO workspaces (
    tenant_id, account_id, workspace_key, display_name, description, status, metadata_jsonb
)
SELECT a.tenant_id, a.id, 'default', 'Default workspace', '', 'active', '{}'::jsonb
FROM accounts a
WHERE NOT EXISTS (
    SELECT 1 FROM workspaces w
    WHERE w.tenant_id = a.tenant_id AND w.account_id = a.id AND w.workspace_key = 'default'
)
ON CONFLICT DO NOTHING;
