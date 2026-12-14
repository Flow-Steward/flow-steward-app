-- Migration: registry_ids_per_account
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Agents, skills and tools keyed by owner (ADR 0084, section 11), step two of two.
-- Migration 20261214110000_registry_owner_keys keyed every agent, skill and tool by
-- (owner_key, id) and made every row that names one name its owner too; every read
-- and write now resolves an id within its account. This step drops the
-- installation-wide unique key on the id, so two accounts may use the same id.
--
-- The rules of step one keep holding: an id is a platform id or an account id,
-- never both; a step names an agent or skill of its own account or a platform one;
-- one statement never changes or removes the rows of one id in two accounts.
-- A plain index on the id keeps lookups by id fast.
--
-- Every statement is safe to run again. The migration deletes no row. Rollback
-- (only while no two accounts share an id) re-adds the three unique keys.

ALTER TABLE ONLY public.registry_agents DROP CONSTRAINT IF EXISTS registry_agents_agent_id_key;
ALTER TABLE ONLY public.registry_skills DROP CONSTRAINT IF EXISTS registry_skills_skill_id_key;
ALTER TABLE ONLY public.registry_tools DROP CONSTRAINT IF EXISTS registry_tools_tool_id_key;

CREATE INDEX IF NOT EXISTS idx_registry_agents_agent_id ON public.registry_agents USING btree (agent_id);
CREATE INDEX IF NOT EXISTS idx_registry_skills_skill_id ON public.registry_skills USING btree (skill_id);
CREATE INDEX IF NOT EXISTS idx_registry_tools_tool_id ON public.registry_tools USING btree (tool_id);
