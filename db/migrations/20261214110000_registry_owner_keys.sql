-- Migration: registry_owner_keys
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Agents, skills and tools keyed by owner (ADR 0084, section 11), step one of two.
-- The key of an agent, skill or tool becomes (owner_key, id): owner_key is the
-- owning account as text, empty for a platform object. Every row that names one
-- names its owner too, so a reference cannot reach the row of another account once
-- two accounts may use the same id (migration 20261214120000_registry_ids_per_account).
--
-- 1. owner_key (generated) on registry_agents, registry_skills and registry_tools;
--    the primary key becomes (owner_key, id). The id stays unique across the
--    installation in this step (registry_*_id_key), so nothing can collide yet.
-- 2. Assignments, contract rows and guardrail scopes carry the owner of the agent,
--    skill or tool they name (agent_owner, skill_owner, tool_owner), taken from the
--    one row their id names today, and reference it by both columns.
-- 3. An id is a platform id or an account id, never both, so a reader that resolves
--    an id within an account (its own row, else a platform row) finds one row. The
--    rule is checked under a transaction advisory lock on the id.
-- 4. A workflow step may name an agent or a skill its account can see: its own or a
--    platform one.
--
-- Every statement is safe to run again and is a no-op on a fresh installation. The
-- migration deletes no row. Rollback is described in ADR 0084, section 11.

-- 1. Owner keys.
ALTER TABLE ONLY public.registry_agents
    ADD COLUMN IF NOT EXISTS owner_key text GENERATED ALWAYS AS (COALESCE((account_id)::text, ''::text)) STORED;
ALTER TABLE ONLY public.registry_skills
    ADD COLUMN IF NOT EXISTS owner_key text GENERATED ALWAYS AS (COALESCE((account_id)::text, ''::text)) STORED;
ALTER TABLE ONLY public.registry_tools
    ADD COLUMN IF NOT EXISTS owner_key text GENERATED ALWAYS AS (COALESCE((account_id)::text, ''::text)) STORED;

-- 2. Owner columns on the rows that name an agent, skill or tool.
ALTER TABLE ONLY public.registry_agent_inputs ADD COLUMN IF NOT EXISTS agent_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_agent_outputs ADD COLUMN IF NOT EXISTS agent_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_agent_skills ADD COLUMN IF NOT EXISTS agent_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_agent_skills ADD COLUMN IF NOT EXISTS skill_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_agent_tools ADD COLUMN IF NOT EXISTS agent_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_agent_tools ADD COLUMN IF NOT EXISTS tool_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_skill_inputs ADD COLUMN IF NOT EXISTS skill_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_skill_outputs ADD COLUMN IF NOT EXISTS skill_owner text DEFAULT ''::text NOT NULL;
ALTER TABLE ONLY public.registry_guardrail_agents ADD COLUMN IF NOT EXISTS agent_owner text DEFAULT ''::text NOT NULL;

-- Older rows take the owner of the one row their id names (ids are still unique).
UPDATE public.registry_agent_inputs AS c SET agent_owner = p.owner_key
  FROM public.registry_agents AS p
 WHERE p.agent_id = c.agent_id AND c.agent_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_agents AS own
                    WHERE own.agent_id = c.agent_id AND own.owner_key = c.agent_owner);
UPDATE public.registry_agent_outputs AS c SET agent_owner = p.owner_key
  FROM public.registry_agents AS p
 WHERE p.agent_id = c.agent_id AND c.agent_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_agents AS own
                    WHERE own.agent_id = c.agent_id AND own.owner_key = c.agent_owner);
UPDATE public.registry_agent_skills AS c SET agent_owner = p.owner_key
  FROM public.registry_agents AS p
 WHERE p.agent_id = c.agent_id AND c.agent_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_agents AS own
                    WHERE own.agent_id = c.agent_id AND own.owner_key = c.agent_owner);
UPDATE public.registry_agent_skills AS c SET skill_owner = p.owner_key
  FROM public.registry_skills AS p
 WHERE p.skill_id = c.skill_id AND c.skill_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_skills AS own
                    WHERE own.skill_id = c.skill_id AND own.owner_key = c.skill_owner);
UPDATE public.registry_agent_tools AS c SET agent_owner = p.owner_key
  FROM public.registry_agents AS p
 WHERE p.agent_id = c.agent_id AND c.agent_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_agents AS own
                    WHERE own.agent_id = c.agent_id AND own.owner_key = c.agent_owner);
UPDATE public.registry_agent_tools AS c SET tool_owner = p.owner_key
  FROM public.registry_tools AS p
 WHERE p.tool_id = c.tool_id AND c.tool_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_tools AS own
                    WHERE own.tool_id = c.tool_id AND own.owner_key = c.tool_owner);
UPDATE public.registry_skill_inputs AS c SET skill_owner = p.owner_key
  FROM public.registry_skills AS p
 WHERE p.skill_id = c.skill_id AND c.skill_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_skills AS own
                    WHERE own.skill_id = c.skill_id AND own.owner_key = c.skill_owner);
UPDATE public.registry_skill_outputs AS c SET skill_owner = p.owner_key
  FROM public.registry_skills AS p
 WHERE p.skill_id = c.skill_id AND c.skill_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_skills AS own
                    WHERE own.skill_id = c.skill_id AND own.owner_key = c.skill_owner);
UPDATE public.registry_guardrail_agents AS c SET agent_owner = p.owner_key
  FROM public.registry_agents AS p
 WHERE p.agent_id = c.agent_id AND c.agent_owner IS DISTINCT FROM p.owner_key
   AND NOT EXISTS (SELECT 1 FROM public.registry_agents AS own
                    WHERE own.agent_id = c.agent_id AND own.owner_key = c.agent_owner);

-- Foreign keys and keys that name an id alone.
ALTER TABLE ONLY public.registry_agent_inputs DROP CONSTRAINT IF EXISTS registry_agent_inputs_agent_id_fkey;
ALTER TABLE ONLY public.registry_agent_inputs DROP CONSTRAINT IF EXISTS registry_agent_inputs_agent_fkey;
ALTER TABLE ONLY public.registry_agent_outputs DROP CONSTRAINT IF EXISTS registry_agent_outputs_agent_id_fkey;
ALTER TABLE ONLY public.registry_agent_outputs DROP CONSTRAINT IF EXISTS registry_agent_outputs_agent_fkey;
ALTER TABLE ONLY public.registry_agent_skills DROP CONSTRAINT IF EXISTS registry_agent_skills_agent_id_fkey;
ALTER TABLE ONLY public.registry_agent_skills DROP CONSTRAINT IF EXISTS registry_agent_skills_agent_fkey;
ALTER TABLE ONLY public.registry_agent_skills DROP CONSTRAINT IF EXISTS registry_agent_skills_skill_id_fkey;
ALTER TABLE ONLY public.registry_agent_skills DROP CONSTRAINT IF EXISTS registry_agent_skills_skill_fkey;
ALTER TABLE ONLY public.registry_agent_tools DROP CONSTRAINT IF EXISTS registry_agent_tools_agent_id_fkey;
ALTER TABLE ONLY public.registry_agent_tools DROP CONSTRAINT IF EXISTS registry_agent_tools_agent_fkey;
ALTER TABLE ONLY public.registry_agent_tools DROP CONSTRAINT IF EXISTS registry_agent_tools_tool_id_fkey;
ALTER TABLE ONLY public.registry_agent_tools DROP CONSTRAINT IF EXISTS registry_agent_tools_tool_fkey;
ALTER TABLE ONLY public.registry_skill_inputs DROP CONSTRAINT IF EXISTS registry_skill_inputs_skill_id_fkey;
ALTER TABLE ONLY public.registry_skill_inputs DROP CONSTRAINT IF EXISTS registry_skill_inputs_skill_fkey;
ALTER TABLE ONLY public.registry_skill_outputs DROP CONSTRAINT IF EXISTS registry_skill_outputs_skill_id_fkey;
ALTER TABLE ONLY public.registry_skill_outputs DROP CONSTRAINT IF EXISTS registry_skill_outputs_skill_fkey;
ALTER TABLE ONLY public.registry_guardrail_agents DROP CONSTRAINT IF EXISTS registry_guardrail_agents_agent_id_fkey;
ALTER TABLE ONLY public.registry_guardrail_agents DROP CONSTRAINT IF EXISTS registry_guardrail_agents_agent_fkey;
ALTER TABLE ONLY public.registry_workflow_steps DROP CONSTRAINT IF EXISTS registry_workflow_steps_skill_id_fkey;
ALTER TABLE ONLY public.registry_agent_skills DROP CONSTRAINT IF EXISTS registry_agent_skills_pkey;
ALTER TABLE ONLY public.registry_agent_tools DROP CONSTRAINT IF EXISTS registry_agent_tools_pkey;
ALTER TABLE ONLY public.registry_guardrail_agents DROP CONSTRAINT IF EXISTS registry_guardrail_agents_pkey;
ALTER TABLE ONLY public.registry_agents DROP CONSTRAINT IF EXISTS registry_agents_pkey;
ALTER TABLE ONLY public.registry_skills DROP CONSTRAINT IF EXISTS registry_skills_pkey;
ALTER TABLE ONLY public.registry_tools DROP CONSTRAINT IF EXISTS registry_tools_pkey;

ALTER TABLE ONLY public.registry_agents
    ADD CONSTRAINT registry_agents_pkey PRIMARY KEY (owner_key, agent_id);
ALTER TABLE ONLY public.registry_skills
    ADD CONSTRAINT registry_skills_pkey PRIMARY KEY (owner_key, skill_id);
ALTER TABLE ONLY public.registry_tools
    ADD CONSTRAINT registry_tools_pkey PRIMARY KEY (owner_key, tool_id);
-- Still unique across the installation in this step; the next migration drops these.
ALTER TABLE ONLY public.registry_agents DROP CONSTRAINT IF EXISTS registry_agents_agent_id_key;
ALTER TABLE ONLY public.registry_agents
    ADD CONSTRAINT registry_agents_agent_id_key UNIQUE (agent_id);
ALTER TABLE ONLY public.registry_skills DROP CONSTRAINT IF EXISTS registry_skills_skill_id_key;
ALTER TABLE ONLY public.registry_skills
    ADD CONSTRAINT registry_skills_skill_id_key UNIQUE (skill_id);
ALTER TABLE ONLY public.registry_tools DROP CONSTRAINT IF EXISTS registry_tools_tool_id_key;
ALTER TABLE ONLY public.registry_tools
    ADD CONSTRAINT registry_tools_tool_id_key UNIQUE (tool_id);

ALTER TABLE ONLY public.registry_agent_skills
    ADD CONSTRAINT registry_agent_skills_pkey PRIMARY KEY (agent_owner, agent_id, skill_id);
ALTER TABLE ONLY public.registry_agent_tools
    ADD CONSTRAINT registry_agent_tools_pkey PRIMARY KEY (agent_owner, agent_id, tool_id);
ALTER TABLE ONLY public.registry_guardrail_agents
    ADD CONSTRAINT registry_guardrail_agents_pkey PRIMARY KEY (guardrail_id, agent_owner, agent_id);

ALTER TABLE ONLY public.registry_agent_inputs
    ADD CONSTRAINT registry_agent_inputs_agent_fkey FOREIGN KEY (agent_owner, agent_id) REFERENCES public.registry_agents(owner_key, agent_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_agent_outputs
    ADD CONSTRAINT registry_agent_outputs_agent_fkey FOREIGN KEY (agent_owner, agent_id) REFERENCES public.registry_agents(owner_key, agent_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_agent_skills
    ADD CONSTRAINT registry_agent_skills_agent_fkey FOREIGN KEY (agent_owner, agent_id) REFERENCES public.registry_agents(owner_key, agent_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_agent_skills
    ADD CONSTRAINT registry_agent_skills_skill_fkey FOREIGN KEY (skill_owner, skill_id) REFERENCES public.registry_skills(owner_key, skill_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_agent_tools
    ADD CONSTRAINT registry_agent_tools_agent_fkey FOREIGN KEY (agent_owner, agent_id) REFERENCES public.registry_agents(owner_key, agent_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_agent_tools
    ADD CONSTRAINT registry_agent_tools_tool_fkey FOREIGN KEY (tool_owner, tool_id) REFERENCES public.registry_tools(owner_key, tool_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_skill_inputs
    ADD CONSTRAINT registry_skill_inputs_skill_fkey FOREIGN KEY (skill_owner, skill_id) REFERENCES public.registry_skills(owner_key, skill_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_skill_outputs
    ADD CONSTRAINT registry_skill_outputs_skill_fkey FOREIGN KEY (skill_owner, skill_id) REFERENCES public.registry_skills(owner_key, skill_id) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_guardrail_agents
    ADD CONSTRAINT registry_guardrail_agents_agent_fkey FOREIGN KEY (agent_owner, agent_id) REFERENCES public.registry_agents(owner_key, agent_id) ON UPDATE CASCADE ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_agent_caps_skill_owner ON public.registry_agent_skills USING btree (skill_owner, skill_id);
CREATE INDEX IF NOT EXISTS idx_agent_tools_tool_owner ON public.registry_agent_tools USING btree (tool_owner, tool_id);

-- 3. An id is a platform id or an account id, never both.
CREATE OR REPLACE FUNCTION public.registry_catalog_id_scope() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    id_column text := TG_ARGV[0];
    object_id text := to_jsonb(NEW) ->> id_column;
    platform_rows boolean;
    account_rows boolean;
BEGIN
    -- Writers of one id queue on a transaction lock, so the second one checks
    -- after the first committed and two concurrent writers cannot both pass.
    PERFORM pg_advisory_xact_lock(
        hashtextextended('flow-steward:' || TG_TABLE_NAME || ':' || object_id, 0));
    EXECUTE format(
        'SELECT EXISTS (SELECT 1 FROM public.%I WHERE %I = $1 AND account_id IS NULL),
                EXISTS (SELECT 1 FROM public.%I WHERE %I = $1 AND account_id IS NOT NULL)',
        TG_TABLE_NAME, id_column, TG_TABLE_NAME, id_column)
      INTO platform_rows, account_rows
     USING object_id;
    IF platform_rows AND account_rows THEN
        RAISE EXCEPTION '% % is used by a platform object and an account object', TG_TABLE_NAME, object_id
            USING ERRCODE = 'unique_violation';
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_registry_agents_id_scope ON public.registry_agents;
CREATE TRIGGER trg_registry_agents_id_scope
    AFTER INSERT OR UPDATE OF account_id, agent_id ON public.registry_agents
    FOR EACH ROW EXECUTE FUNCTION public.registry_catalog_id_scope('agent_id');
DROP TRIGGER IF EXISTS trg_registry_skills_id_scope ON public.registry_skills;
CREATE TRIGGER trg_registry_skills_id_scope
    AFTER INSERT OR UPDATE OF account_id, skill_id ON public.registry_skills
    FOR EACH ROW EXECUTE FUNCTION public.registry_catalog_id_scope('skill_id');
DROP TRIGGER IF EXISTS trg_registry_tools_id_scope ON public.registry_tools;
CREATE TRIGGER trg_registry_tools_id_scope
    AFTER INSERT OR UPDATE OF account_id, tool_id ON public.registry_tools
    FOR EACH ROW EXECUTE FUNCTION public.registry_catalog_id_scope('tool_id');

-- 4. A step names an agent or skill its account can see: its own or a platform one.
--    A skill must exist (it replaces the foreign key on skill_id); an agent and a
--    published block may be missing, as before.
CREATE OR REPLACE FUNCTION public.registry_workflow_steps_same_account() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    block text;
BEGIN
    IF COALESCE(NEW.agent_id, '') <> '' AND EXISTS (
        SELECT 1 FROM public.registry_agents AS a WHERE a.agent_id = NEW.agent_id
    ) AND NOT EXISTS (
        SELECT 1 FROM public.registry_agents AS a
         WHERE a.agent_id = NEW.agent_id
           AND (a.account_id IS NULL OR a.account_id = NEW.account_id)
    ) THEN
        RAISE EXCEPTION 'step % names an agent of another account', NEW.step_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF NEW.skill_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.registry_skills AS s
         WHERE s.skill_id = NEW.skill_id
           AND (s.account_id IS NULL OR s.account_id = NEW.account_id)
    ) THEN
        IF EXISTS (SELECT 1 FROM public.registry_skills AS s WHERE s.skill_id = NEW.skill_id) THEN
            RAISE EXCEPTION 'step % names a skill of another account', NEW.step_id
                USING ERRCODE = 'foreign_key_violation';
        END IF;
        RAISE EXCEPTION 'insert or update on table "registry_workflow_steps" violates foreign key constraint "registry_workflow_steps_skill_id_fkey"'
            USING ERRCODE = 'foreign_key_violation',
                  DETAIL = format('Key (skill_id)=(%s) is not present in table "registry_skills".', NEW.skill_id);
    END IF;
    FOREACH block IN ARRAY ARRAY[
        NEW.block_key,
        NEW.override ->> 'published_block_key',
        NEW.override ->> 'block_key'
    ] LOOP
        IF COALESCE(block, '') <> '' AND EXISTS (
            SELECT 1 FROM public.registry_published_block_contracts AS b
             WHERE b.block_key = block
        ) AND NOT EXISTS (
            SELECT 1 FROM public.registry_published_block_contracts AS b
             WHERE b.block_key = block
               AND (b.account_id IS NULL OR b.account_id = NEW.account_id)
        ) THEN
            RAISE EXCEPTION 'step % names a published block of another account', NEW.step_id
                USING ERRCODE = 'foreign_key_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;

-- A skill a step names cannot be removed (it replaces ON DELETE RESTRICT): a
-- platform skill by the steps of any account, an account's skill by its own steps.
CREATE OR REPLACE FUNCTION public.registry_skills_restrict_steps() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.registry_workflow_steps AS st
         WHERE st.skill_id = OLD.skill_id
           AND (OLD.account_id IS NULL OR st.account_id = OLD.account_id)
    ) THEN
        RAISE EXCEPTION 'update or delete on table "registry_skills" violates foreign key constraint "registry_workflow_steps_skill_id_fkey" on table "registry_workflow_steps"'
            USING ERRCODE = 'foreign_key_violation',
                  DETAIL = format('Key (skill_id)=(%s) is still referenced from table "registry_workflow_steps".', OLD.skill_id);
    END IF;
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS trg_registry_skills_restrict_steps ON public.registry_skills;
CREATE TRIGGER trg_registry_skills_restrict_steps
    BEFORE DELETE ON public.registry_skills
    FOR EACH ROW EXECUTE FUNCTION public.registry_skills_restrict_steps();

-- 5. A row that names an agent, skill or tool without its owner takes the owner of
--    the one row its id names: a platform row, else the only row with that id. When
--    several accounts use the id the owner is left empty, the composite foreign key
--    refuses the row, and the writer must name the owner.
CREATE OR REPLACE FUNCTION public.registry_fill_catalog_owner() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    parent_table text := TG_ARGV[0];
    id_column text := TG_ARGV[1];
    owner_column text := TG_ARGV[2];
    object_id text := to_jsonb(NEW) ->> id_column;
    current_owner text := COALESCE(to_jsonb(NEW) ->> owner_column, '');
    owners text[];
BEGIN
    IF object_id IS NULL OR current_owner <> '' THEN
        RETURN NEW;
    END IF;
    EXECUTE format('SELECT array_agg(owner_key) FROM public.%I WHERE %I = $1', parent_table, id_column)
       INTO owners
      USING object_id;
    IF owners IS NULL OR '' = ANY (owners) OR cardinality(owners) <> 1 THEN
        RETURN NEW;
    END IF;
    NEW := jsonb_populate_record(NEW, jsonb_build_object(owner_column, owners[1]));
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_registry_agent_inputs_owner ON public.registry_agent_inputs;
CREATE TRIGGER trg_registry_agent_inputs_owner BEFORE INSERT OR UPDATE OF agent_id, agent_owner
    ON public.registry_agent_inputs FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_agents', 'agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_outputs_owner ON public.registry_agent_outputs;
CREATE TRIGGER trg_registry_agent_outputs_owner BEFORE INSERT OR UPDATE OF agent_id, agent_owner
    ON public.registry_agent_outputs FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_agents', 'agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_skills_agent_owner ON public.registry_agent_skills;
CREATE TRIGGER trg_registry_agent_skills_agent_owner BEFORE INSERT OR UPDATE OF agent_id, agent_owner
    ON public.registry_agent_skills FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_agents', 'agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_skills_skill_owner ON public.registry_agent_skills;
CREATE TRIGGER trg_registry_agent_skills_skill_owner BEFORE INSERT OR UPDATE OF skill_id, skill_owner
    ON public.registry_agent_skills FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_skills', 'skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_tools_agent_owner ON public.registry_agent_tools;
CREATE TRIGGER trg_registry_agent_tools_agent_owner BEFORE INSERT OR UPDATE OF agent_id, agent_owner
    ON public.registry_agent_tools FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_agents', 'agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_tools_tool_owner ON public.registry_agent_tools;
CREATE TRIGGER trg_registry_agent_tools_tool_owner BEFORE INSERT OR UPDATE OF tool_id, tool_owner
    ON public.registry_agent_tools FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_tools', 'tool_id', 'tool_owner');
DROP TRIGGER IF EXISTS trg_registry_skill_inputs_owner ON public.registry_skill_inputs;
CREATE TRIGGER trg_registry_skill_inputs_owner BEFORE INSERT OR UPDATE OF skill_id, skill_owner
    ON public.registry_skill_inputs FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_skills', 'skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_skill_outputs_owner ON public.registry_skill_outputs;
CREATE TRIGGER trg_registry_skill_outputs_owner BEFORE INSERT OR UPDATE OF skill_id, skill_owner
    ON public.registry_skill_outputs FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_skills', 'skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_guardrail_agents_owner ON public.registry_guardrail_agents;
CREATE TRIGGER trg_registry_guardrail_agents_owner BEFORE INSERT OR UPDATE OF agent_id, agent_owner
    ON public.registry_guardrail_agents FOR EACH ROW
    EXECUTE FUNCTION public.registry_fill_catalog_owner('registry_agents', 'agent_id', 'agent_owner');

-- 6. One statement never changes or removes the rows of one id in two accounts. A
--    writer that names an id without its owner therefore fails instead of reaching
--    another account's row once ids are per account.
CREATE OR REPLACE FUNCTION public.registry_single_owner_per_id() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    id_column text := TG_ARGV[0];
    owner_column text := TG_ARGV[1];
    crossing boolean;
BEGIN
    EXECUTE format(
        'SELECT EXISTS (SELECT 1 FROM changed_rows GROUP BY %I HAVING count(DISTINCT %I) > 1)',
        id_column, owner_column)
       INTO crossing;
    IF crossing THEN
        RAISE EXCEPTION 'one statement on % reached the rows of one % in several accounts', TG_TABLE_NAME, id_column
            USING ERRCODE = 'cardinality_violation';
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_registry_agents_single_owner_upd ON public.registry_agents;
CREATE TRIGGER trg_registry_agents_single_owner_upd AFTER UPDATE ON public.registry_agents
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'owner_key');
DROP TRIGGER IF EXISTS trg_registry_agents_single_owner_del ON public.registry_agents;
CREATE TRIGGER trg_registry_agents_single_owner_del AFTER DELETE ON public.registry_agents
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'owner_key');
DROP TRIGGER IF EXISTS trg_registry_skills_single_owner_upd ON public.registry_skills;
CREATE TRIGGER trg_registry_skills_single_owner_upd AFTER UPDATE ON public.registry_skills
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('skill_id', 'owner_key');
DROP TRIGGER IF EXISTS trg_registry_skills_single_owner_del ON public.registry_skills;
CREATE TRIGGER trg_registry_skills_single_owner_del AFTER DELETE ON public.registry_skills
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('skill_id', 'owner_key');
DROP TRIGGER IF EXISTS trg_registry_tools_single_owner_upd ON public.registry_tools;
CREATE TRIGGER trg_registry_tools_single_owner_upd AFTER UPDATE ON public.registry_tools
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('tool_id', 'owner_key');
DROP TRIGGER IF EXISTS trg_registry_tools_single_owner_del ON public.registry_tools;
CREATE TRIGGER trg_registry_tools_single_owner_del AFTER DELETE ON public.registry_tools
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('tool_id', 'owner_key');
DROP TRIGGER IF EXISTS trg_registry_agent_inputs_single_owner_upd ON public.registry_agent_inputs;
CREATE TRIGGER trg_registry_agent_inputs_single_owner_upd AFTER UPDATE ON public.registry_agent_inputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_inputs_single_owner_del ON public.registry_agent_inputs;
CREATE TRIGGER trg_registry_agent_inputs_single_owner_del AFTER DELETE ON public.registry_agent_inputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_outputs_single_owner_upd ON public.registry_agent_outputs;
CREATE TRIGGER trg_registry_agent_outputs_single_owner_upd AFTER UPDATE ON public.registry_agent_outputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_outputs_single_owner_del ON public.registry_agent_outputs;
CREATE TRIGGER trg_registry_agent_outputs_single_owner_del AFTER DELETE ON public.registry_agent_outputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_skills_single_owner_upd ON public.registry_agent_skills;
CREATE TRIGGER trg_registry_agent_skills_single_owner_upd AFTER UPDATE ON public.registry_agent_skills
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_skills_single_owner_del ON public.registry_agent_skills;
CREATE TRIGGER trg_registry_agent_skills_single_owner_del AFTER DELETE ON public.registry_agent_skills
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_tools_single_owner_upd ON public.registry_agent_tools;
CREATE TRIGGER trg_registry_agent_tools_single_owner_upd AFTER UPDATE ON public.registry_agent_tools
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_agent_tools_single_owner_del ON public.registry_agent_tools;
CREATE TRIGGER trg_registry_agent_tools_single_owner_del AFTER DELETE ON public.registry_agent_tools
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_skill_inputs_single_owner_upd ON public.registry_skill_inputs;
CREATE TRIGGER trg_registry_skill_inputs_single_owner_upd AFTER UPDATE ON public.registry_skill_inputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_skill_inputs_single_owner_del ON public.registry_skill_inputs;
CREATE TRIGGER trg_registry_skill_inputs_single_owner_del AFTER DELETE ON public.registry_skill_inputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_skill_outputs_single_owner_upd ON public.registry_skill_outputs;
CREATE TRIGGER trg_registry_skill_outputs_single_owner_upd AFTER UPDATE ON public.registry_skill_outputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_skill_outputs_single_owner_del ON public.registry_skill_outputs;
CREATE TRIGGER trg_registry_skill_outputs_single_owner_del AFTER DELETE ON public.registry_skill_outputs
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('skill_id', 'skill_owner');
DROP TRIGGER IF EXISTS trg_registry_guardrail_agents_single_owner_upd ON public.registry_guardrail_agents;
CREATE TRIGGER trg_registry_guardrail_agents_single_owner_upd AFTER UPDATE ON public.registry_guardrail_agents
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
DROP TRIGGER IF EXISTS trg_registry_guardrail_agents_single_owner_del ON public.registry_guardrail_agents;
CREATE TRIGGER trg_registry_guardrail_agents_single_owner_del AFTER DELETE ON public.registry_guardrail_agents
    REFERENCING OLD TABLE AS changed_rows FOR EACH STATEMENT
    EXECUTE FUNCTION public.registry_single_owner_per_id('agent_id', 'agent_owner');
