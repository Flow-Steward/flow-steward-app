-- Pre-1.0 canonical runtime observation storage; dynamic process incarnations only.
CREATE TABLE public.fs_runtime_status_current (
    id uuid PRIMARY KEY,
    schema_version integer NOT NULL CHECK (schema_version = 1),
    installation_id text NOT NULL CHECK (char_length(installation_id) BETWEEN 1 AND 128),
    deployment_profile text NOT NULL CHECK (deployment_profile IN ('compact', 'scalable')),
    service_type text NOT NULL CHECK (service_type ~ '^[a-z][a-z0-9_.-]{0,127}$'),
    instance_id uuid NOT NULL,
    incarnation_id uuid NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    observed_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone NOT NULL,
    source text NOT NULL CHECK (source ~ '^[a-z][a-z0-9_.:/-]{0,127}$'),
    payload jsonb NOT NULL CHECK (
        jsonb_typeof(payload) = 'object'
        AND payload @> '{"type":"runtime_status","version":1}'::jsonb
    ),
    CONSTRAINT uq_fs_runtime_status_observation UNIQUE
        (installation_id, service_type, instance_id, incarnation_id, source)
);

CREATE INDEX idx_fs_runtime_status_current_scope
    ON public.fs_runtime_status_current (installation_id, deployment_profile, service_type);
CREATE INDEX idx_fs_runtime_status_current_retention
    ON public.fs_runtime_status_current (installation_id, received_at, id);

-- Deliberately no cascading current-row FK: history has independent retention.
CREATE TABLE public.fs_runtime_status_history (
    id uuid PRIMARY KEY,
    current_record_id uuid NOT NULL,
    schema_version integer NOT NULL CHECK (schema_version = 1),
    installation_id text NOT NULL CHECK (char_length(installation_id) BETWEEN 1 AND 128),
    deployment_profile text NOT NULL CHECK (deployment_profile IN ('compact', 'scalable')),
    service_type text NOT NULL CHECK (service_type ~ '^[a-z][a-z0-9_.-]{0,127}$'),
    instance_id uuid NOT NULL,
    incarnation_id uuid NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    observed_at timestamp with time zone NOT NULL,
    received_at timestamp with time zone NOT NULL,
    source text NOT NULL CHECK (source ~ '^[a-z][a-z0-9_.:/-]{0,127}$'),
    payload jsonb NOT NULL CHECK (
        jsonb_typeof(payload) = 'object'
        AND payload @> '{"type":"runtime_status","version":1}'::jsonb
    ),
    CONSTRAINT uq_fs_runtime_status_history_sequence UNIQUE (current_record_id, sequence)
);

CREATE INDEX idx_fs_runtime_status_history_retention
    ON public.fs_runtime_status_history (installation_id, received_at, id);

-- Pre-1.0 tabular snapshot publication authority. Parquet remains in the artifact plane.
CREATE TABLE public.fs_tabular_snapshot_heads (
    account_id uuid NOT NULL,
    project_id uuid NOT NULL,
    workflow_id text NOT NULL CHECK (btrim(workflow_id) <> ''),
    profile_key text NOT NULL CHECK (btrim(profile_key) <> ''),
    revision bigint DEFAULT 0 NOT NULL CHECK (revision >= 0),
    snapshot_artifact_id text DEFAULT '' NOT NULL,
    metadata_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(metadata_jsonb) = 'object'),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT fs_tabular_snapshot_heads_pkey
        PRIMARY KEY (account_id, project_id, workflow_id, profile_key),
    CONSTRAINT fs_tabular_snapshot_heads_ref_check CHECK (
        (revision = 0 AND snapshot_artifact_id = '')
        OR (revision > 0 AND btrim(snapshot_artifact_id) <> '')
    ),
    CONSTRAINT fs_tabular_snapshot_heads_project_account_fkey
        FOREIGN KEY (project_id, account_id) REFERENCES public.projects(id, account_id)
        ON DELETE CASCADE
);

CREATE TABLE public.fs_tabular_snapshot_commits (
    account_id uuid NOT NULL,
    project_id uuid NOT NULL,
    workflow_id text NOT NULL,
    profile_key text NOT NULL,
    candidate_artifact_id text NOT NULL CHECK (btrim(candidate_artifact_id) <> ''),
    revision bigint NOT NULL CHECK (revision > 0),
    previous_snapshot_artifact_id text DEFAULT '' NOT NULL,
    metadata_jsonb jsonb NOT NULL CHECK (jsonb_typeof(metadata_jsonb) = 'object'),
    committed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT fs_tabular_snapshot_commits_pkey
        PRIMARY KEY (account_id, project_id, workflow_id, profile_key, candidate_artifact_id),
    CONSTRAINT fs_tabular_snapshot_commits_revision_key
        UNIQUE (account_id, project_id, workflow_id, profile_key, revision),
    CONSTRAINT fs_tabular_snapshot_commits_scope_fkey
        FOREIGN KEY (account_id, project_id, workflow_id, profile_key)
        REFERENCES public.fs_tabular_snapshot_heads(account_id, project_id, workflow_id, profile_key)
        ON DELETE CASCADE
);

-- Inbound OAuth for the MCP server (ADR 0047). Protocol-owned records, separate from
-- personal_access_tokens. Raw codes and tokens are never stored: only SHA-256 hashes.
-- Not part of the required startup contract: a database without them reports the
-- OAuth readiness blocker storage_missing and keeps serving PATs.
CREATE TABLE public.oauth_clients (
    client_id text PRIMARY KEY CHECK (char_length(client_id) BETWEEN 1 AND 2048),
    client_name text DEFAULT ''::text NOT NULL,
    redirect_uris_jsonb jsonb NOT NULL CHECK (jsonb_typeof(redirect_uris_jsonb) = 'array'),
    metadata_sha256 text NOT NULL,
    fetched_at timestamp with time zone NOT NULL,
    cache_expires_at timestamp with time zone NOT NULL,
    first_seen_at timestamp with time zone NOT NULL,
    last_used_at timestamp with time zone
);

CREATE TABLE public.oauth_grants (
    id uuid PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    account_id uuid NOT NULL,
    client_id text NOT NULL REFERENCES public.oauth_clients(client_id) ON DELETE RESTRICT,
    client_name_snapshot text NOT NULL,
    resource text NOT NULL,
    preset text NOT NULL,
    scopes_jsonb jsonb NOT NULL CHECK (jsonb_typeof(scopes_jsonb) = 'array'),
    allowed_project_ids_jsonb jsonb NOT NULL CHECK (jsonb_typeof(allowed_project_ids_jsonb) = 'array'),
    allowed_workflow_ids_jsonb jsonb DEFAULT '[]'::jsonb NOT NULL
        CHECK (jsonb_typeof(allowed_workflow_ids_jsonb) = 'array'),
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    last_used_at timestamp with time zone,
    revoked_at timestamp with time zone,
    revoked_reason text,
    CONSTRAINT chk_oauth_grants_lifetime CHECK (
        expires_at > created_at AND expires_at <= created_at + interval '90 days'
    )
);

CREATE TABLE public.oauth_authorizations (
    id uuid PRIMARY KEY,
    client_id text NOT NULL REFERENCES public.oauth_clients(client_id) ON DELETE CASCADE,
    redirect_uri text NOT NULL,
    resource text NOT NULL,
    code_challenge text NOT NULL,
    state text,
    requested_scopes_jsonb jsonb NOT NULL CHECK (jsonb_typeof(requested_scopes_jsonb) = 'array'),
    browser_binding_hash text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    decided_at timestamp with time zone,
    decision text CHECK (decision IN ('approved', 'denied')),
    user_id uuid REFERENCES public.users(id) ON DELETE CASCADE,
    account_id uuid,
    preset text,
    scopes_jsonb jsonb,
    allowed_project_ids_jsonb jsonb,
    grant_expires_at timestamp with time zone,
    code_hash text UNIQUE,
    code_expires_at timestamp with time zone,
    code_consumed_at timestamp with time zone,
    grant_id uuid REFERENCES public.oauth_grants(id) ON DELETE SET NULL
);

CREATE TABLE public.oauth_access_tokens (
    id uuid PRIMARY KEY,
    token_hash text NOT NULL UNIQUE,
    grant_id uuid NOT NULL REFERENCES public.oauth_grants(id) ON DELETE CASCADE,
    scopes_jsonb jsonb NOT NULL CHECK (jsonb_typeof(scopes_jsonb) = 'array'),
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL
);

CREATE TABLE public.oauth_refresh_tokens (
    id uuid PRIMARY KEY,
    token_hash text NOT NULL UNIQUE,
    grant_id uuid NOT NULL REFERENCES public.oauth_grants(id) ON DELETE CASCADE,
    parent_id uuid REFERENCES public.oauth_refresh_tokens(id) ON DELETE SET NULL,
    created_at timestamp with time zone NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone
);

CREATE INDEX idx_oauth_grants_user_revoked ON public.oauth_grants (user_id, revoked_at);
CREATE INDEX idx_oauth_access_tokens_grant ON public.oauth_access_tokens (grant_id);
CREATE INDEX idx_oauth_refresh_tokens_grant ON public.oauth_refresh_tokens (grant_id);
CREATE INDEX idx_oauth_authorizations_expires ON public.oauth_authorizations (expires_at);

-- Secret catalog (ADR 0055): identity, metadata, bindings and approved use of shared
-- secrets. Values stay in secret_refs under storage_ref_key. platform_upgrade_phases
-- records the data phases of database upgrade (ADR 0054). This block is
-- db/migrations/20261103090000_secret_catalog.sql without IF NOT EXISTS, after
-- 20261104120000_secret_catalog_installation_wide.sql emptied the owner columns.
CREATE TABLE public.catalog_secrets (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE RESTRICT,
    -- Unused since 20261104120000: kept, empty, because
    -- db/migrations/20261103090000_secret_catalog.sql names it.
    workspace_id uuid,
    -- The project that owns the secret (ADR 0076 section 8c); NULL for a secret of
    -- the whole company. Foreign key catalog_secrets_project_account_fkey at the end of
    -- this file (migration 20261215140000_workflow_places_lock.sql).
    project_id uuid,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    description text DEFAULT ''::text NOT NULL CHECK (char_length(description) <= 2000),
    storage_ref_key text NOT NULL CHECK (char_length(storage_ref_key) BETWEEN 1 AND 512),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    metadata_updated_at timestamp with time zone DEFAULT now() NOT NULL,
    metadata_updated_by text DEFAULT ''::text NOT NULL,
    value_updated_at timestamp with time zone DEFAULT now() NOT NULL,
    value_updated_by text DEFAULT ''::text NOT NULL,
    CONSTRAINT catalog_secrets_storage_ref_key UNIQUE (account_id, storage_ref_key),
    CONSTRAINT catalog_secrets_id_account_key UNIQUE (id, account_id)
);

CREATE TABLE public.catalog_secret_bindings (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL,
    secret_id uuid NOT NULL,
    consumer_kind text NOT NULL,
    project_connection_id text REFERENCES public.project_connections(connection_id) ON DELETE CASCADE,
    workflow_id text,
    consumer_project_id uuid REFERENCES public.projects(id) ON DELETE CASCADE,
    data_connection_id text REFERENCES public.workspace_data_connections(connection_id) ON DELETE CASCADE,
    mcp_connector_id text REFERENCES public.mcp_connectors(connector_id) ON DELETE CASCADE,
    llm_provider_install_id text,
    field_name text NOT NULL
        CHECK (char_length(btrim(field_name)) BETWEEN 1 AND 200 AND field_name NOT LIKE '\_oauth\_%'),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    CONSTRAINT catalog_secret_bindings_secret_fkey FOREIGN KEY (secret_id, account_id)
        REFERENCES public.catalog_secrets(id, account_id) ON DELETE RESTRICT,
    CONSTRAINT catalog_secret_bindings_consumer_kind_check CHECK (consumer_kind = ANY (ARRAY[
        'project_connection'::text, 'workflow_input'::text, 'data_connection'::text,
        'mcp_connector'::text, 'llm_provider'::text])),
    CONSTRAINT catalog_secret_bindings_consumer_check CHECK (
        num_nonnulls(project_connection_id, workflow_id, data_connection_id,
                     mcp_connector_id, llm_provider_install_id) = 1
        AND ((consumer_kind = 'project_connection' AND project_connection_id IS NOT NULL)
          OR (consumer_kind = 'workflow_input'
              AND workflow_id IS NOT NULL AND consumer_project_id IS NOT NULL)
          OR (consumer_kind = 'data_connection' AND data_connection_id IS NOT NULL)
          OR (consumer_kind = 'mcp_connector' AND mcp_connector_id IS NOT NULL)
          OR (consumer_kind = 'llm_provider' AND llm_provider_install_id IS NOT NULL))),
    CONSTRAINT catalog_secret_bindings_connection_field_key UNIQUE (project_connection_id, field_name),
    CONSTRAINT catalog_secret_bindings_workflow_field_key UNIQUE (account_id, workflow_id, field_name),
    CONSTRAINT catalog_secret_bindings_data_connection_field_key UNIQUE (data_connection_id, field_name),
    CONSTRAINT catalog_secret_bindings_mcp_connector_field_key UNIQUE (mcp_connector_id, field_name),
    CONSTRAINT catalog_secret_bindings_llm_provider_field_key UNIQUE (llm_provider_install_id, field_name)
);

CREATE TABLE public.catalog_secret_approvals (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE RESTRICT,
    consumer_kind text NOT NULL
        CHECK (consumer_kind = ANY (ARRAY['project_connection'::text, 'workflow'::text])),
    project_connection_id text REFERENCES public.project_connections(connection_id) ON DELETE CASCADE,
    workflow_id text,
    fingerprint text NOT NULL CHECK (fingerprint ~ '^sha256:[0-9a-f]{64}$'),
    projection_jsonb jsonb NOT NULL CHECK (jsonb_typeof(projection_jsonb) = 'object'),
    approved_by text NOT NULL CHECK (char_length(btrim(approved_by)) > 0),
    approved_by_kind text NOT NULL CHECK (approved_by_kind = ANY (ARRAY['human'::text, 'upgrade'::text])),
    approved_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT catalog_secret_approvals_consumer_check CHECK (
        (consumer_kind = 'project_connection'
            AND project_connection_id IS NOT NULL AND workflow_id IS NULL)
        OR (consumer_kind = 'workflow' AND workflow_id IS NOT NULL
            AND project_connection_id IS NULL)),
    CONSTRAINT catalog_secret_approvals_connection_key UNIQUE (project_connection_id),
    CONSTRAINT catalog_secret_approvals_workflow_key UNIQUE (account_id, workflow_id)
);

-- A workflow consumer names a workflow of its own account (ADR 0020, step C4b).
-- Migration 20261205000500_workflow_account_identity.sql makes the same change.
ALTER TABLE ONLY public.catalog_secret_bindings
    ADD CONSTRAINT catalog_secret_bindings_workflow_id_fkey FOREIGN KEY (account_id, workflow_id)
    REFERENCES public.registry_workflows(account_id, workflow_id) ON DELETE CASCADE;
ALTER TABLE ONLY public.catalog_secret_approvals
    ADD CONSTRAINT catalog_secret_approvals_workflow_id_fkey FOREIGN KEY (account_id, workflow_id)
    REFERENCES public.registry_workflows(account_id, workflow_id) ON DELETE CASCADE;

CREATE TABLE public.platform_upgrade_phases (
    phase_id text PRIMARY KEY CHECK (phase_id ~ '^[a-z][a-z0-9_]{2,127}$'),
    release_version text NOT NULL,
    summary_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(summary_jsonb) = 'object'),
    completed_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE INDEX idx_catalog_secrets_scope ON public.catalog_secrets (account_id, workspace_id, project_id);
CREATE INDEX idx_catalog_secret_bindings_secret ON public.catalog_secret_bindings (secret_id);

-- Connection slots of extension workflows (ADR 0068): one connection a project
-- chose per declared slot, keyed by install and local workflow id.
CREATE TABLE public.workflow_connection_slot_choices (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    source_install_id text NOT NULL CHECK (btrim(source_install_id) <> ''::text),
    local_workflow_id text NOT NULL CHECK (btrim(local_workflow_id) <> ''::text),
    slot text NOT NULL CHECK (slot ~ '^[a-z][a-z0-9_]{0,62}$'::text),
    connection_id text NOT NULL,
    chosen_by text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT workflow_connection_slot_choices_pkey
        PRIMARY KEY (account_id, project_id, source_install_id, local_workflow_id, slot),
    CONSTRAINT workflow_connection_slot_choices_connection_fkey
        FOREIGN KEY (connection_id, project_id, account_id)
        REFERENCES public.project_connections(connection_id, project_id, account_id)
        ON DELETE CASCADE
);

CREATE INDEX idx_workflow_connection_slot_choices_install
    ON public.workflow_connection_slot_choices (account_id, source_install_id);
CREATE INDEX idx_workflow_connection_slot_choices_connection
    ON public.workflow_connection_slot_choices (connection_id);

-- Events delivered to Wait steps (ADR 0071): one resume_waits item of an
-- extension response, kept until a run of the same account and project that waits
-- for that source, key and type takes it, and deleted 7 days after it arrived.
CREATE TABLE public.workflow_wait_events (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    source text NOT NULL CHECK (btrim(source) <> ''::text),
    extension_install_id text DEFAULT ''::text NOT NULL,
    correlation_key text NOT NULL CHECK (char_length(correlation_key) BETWEEN 1 AND 256),
    event_type text NOT NULL CHECK (event_type ~ '^[a-z0-9][a-z0-9_.:-]{0,127}$'::text),
    payload jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'::text),
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    consumed_at timestamp with time zone,
    consumed_job_id uuid,
    consumed_wait_id text,
    CONSTRAINT workflow_wait_events_delivery_key
        UNIQUE (project_id, source, correlation_key, event_type)
);

CREATE INDEX idx_workflow_wait_events_open
    ON public.workflow_wait_events (project_id, source, correlation_key)
    WHERE consumed_at IS NULL;
CREATE INDEX idx_workflow_wait_events_received
    ON public.workflow_wait_events (received_at);
CREATE INDEX idx_jobs_workflow_wait_event_key
    ON public.jobs USING btree (((meta -> 'workflow_wait'::text) ->> 'correlation_key'::text))
    WHERE (status = 'awaiting_event'::text);
CREATE INDEX idx_jobs_workflow_wait_event_due
    ON public.jobs USING btree (((((meta -> 'workflow_wait'::text) ->> 'due_epoch_ms'::text))::bigint), id)
    WHERE (status = 'awaiting_event'::text);

-- One local authenticator slot and user-bound recovery codes.
CREATE TABLE public.auth_totp_factors (
    user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    secret_enc text,
    pending_secret_enc text,
    pending_expires_at timestamp with time zone,
    last_used_step bigint
);

CREATE TABLE public.auth_mfa_recovery_codes (
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    code_hash text NOT NULL,
    PRIMARY KEY (user_id, code_hash)
);

-- Password age follows writes to the stored credential, including resets.
CREATE FUNCTION public.update_password_changed_at() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog
    AS $$
DECLARE
    old_deadline timestamp with time zone := OLD.password_changed_at + make_interval(hours => 8760);
BEGIN
    NEW.password_changed_at = clock_timestamp();
    -- A pending enrollment was authorized by a password that has changed.
    UPDATE public.auth_totp_factors
    SET pending_secret_enc = NULL, pending_expires_at = NULL
    WHERE user_id = NEW.id AND pending_secret_enc IS NOT NULL;
    IF old_deadline <= NEW.password_changed_at THEN
        -- Updating the credential must not restore access through old sessions.
        UPDATE public.auth_sessions
        SET expires_at = old_deadline
        WHERE user_id = NEW.id
          AND revoked = false
          AND expires_at > old_deadline;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_users_password_changed
    BEFORE UPDATE OF password_hash ON public.users
    FOR EACH ROW
    WHEN (old.password_hash IS DISTINCT FROM new.password_hash)
    EXECUTE FUNCTION public.update_password_changed_at();

-- Retain only the ten most recent prior password hashes per user.
CREATE TABLE public.auth_password_history (
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    id bigint GENERATED ALWAYS AS IDENTITY,
    password_hash text NOT NULL,
    PRIMARY KEY (user_id, id)
);

CREATE FUNCTION public.archive_previous_password_hash() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog
    AS $$
BEGIN
    INSERT INTO public.auth_password_history (user_id, password_hash)
    VALUES (OLD.id, OLD.password_hash);

    DELETE FROM public.auth_password_history AS history
    WHERE history.user_id = OLD.id
      AND history.id IN (
          SELECT older.id
          FROM public.auth_password_history AS older
          WHERE older.user_id = OLD.id
          ORDER BY older.id DESC
          OFFSET 10
      );
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_users_archive_previous_password
    AFTER UPDATE OF password_hash ON public.users
    FOR EACH ROW
    WHEN (old.password_hash IS DISTINCT FROM new.password_hash)
    EXECUTE FUNCTION public.archive_previous_password_hash();

-- A connection_poll result is judged against its connection as it is now. The
-- poll transaction locks the connection row, compares the state_version and
-- config_generation the poll started from, and writes the events, their
-- dispatch records and the cursor together. config_generation moves whenever
-- the polled configuration changes: the connection is enabled or disabled,
-- changes type, gets other settings (the oauth lifecycle block excluded, which
-- every token refresh rewrites) or is reauthorized. Every such UPDATE holds the
-- same row lock as the poll transaction.
CREATE FUNCTION public.project_connection_bump_config_generation() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog
    AS $$
BEGIN
    IF NEW.config_generation = OLD.config_generation AND (
        NEW.enabled IS DISTINCT FROM OLD.enabled
        OR NEW.connection_type IS DISTINCT FROM OLD.connection_type
        OR (NEW.connection_config - 'oauth') IS DISTINCT FROM (OLD.connection_config - 'oauth')
        OR NEW.oauth_authorization_revision IS DISTINCT FROM OLD.oauth_authorization_revision
    ) THEN
        NEW.config_generation := OLD.config_generation + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_project_connections_config_generation
    BEFORE UPDATE ON public.project_connections
    FOR EACH ROW
    EXECUTE FUNCTION public.project_connection_bump_config_generation();

-- One row per provider event, unique on its provider-given source_id. A replayed
-- poll page writes no second row and no new dispatch records.
CREATE TABLE public.provider_event_inbox (
    event_row_id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    provider_key text NOT NULL CHECK (btrim(provider_key) <> ''::text),
    source_id text NOT NULL CHECK (char_length(source_id) BETWEEN 1 AND 512),
    event_type text NOT NULL CHECK (btrim(event_type) <> ''::text),
    payload jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'::text),
    connection_id text,
    config_generation bigint,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT provider_event_inbox_source_key UNIQUE (project_id, provider_key, source_id)
);

CREATE INDEX idx_provider_event_inbox_received ON public.provider_event_inbox USING btree (received_at);

-- One row per workflow a provider event starts, keyed like its delivery
-- (project|workflow|task). A job is created, the delivery recorded and the row
-- marked accepted in one transaction; a periodic sweep retries pending rows.
CREATE TABLE public.provider_event_dispatches (
    delivery_key text PRIMARY KEY CHECK (char_length(delivery_key) BETWEEN 1 AND 1024),
    event_row_id uuid NOT NULL REFERENCES public.provider_event_inbox(event_row_id) ON DELETE CASCADE,
    project_id uuid NOT NULL REFERENCES public.projects(id) ON DELETE CASCADE,
    provider_key text NOT NULL,
    workflow_id text NOT NULL,
    trigger_id text NOT NULL,
    connection_id text,
    config_generation bigint,
    status text DEFAULT 'pending'::text NOT NULL,
    job_id uuid,
    reason text DEFAULT ''::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT provider_event_dispatches_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'accepted'::text, 'failed'::text])))
);

CREATE INDEX idx_provider_event_dispatches_pending ON public.provider_event_dispatches USING btree (updated_at) WHERE (status = 'pending'::text);
CREATE INDEX idx_provider_event_dispatches_event ON public.provider_event_dispatches USING btree (event_row_id);

-- The system email sender is confirmed against counters that only grow, never
-- against a hash of current values that an undone change would match again.
-- sender_revision moves on every change that can alter who a connection sends
-- as: it is enabled or disabled (either direction), retyped, moved to another
-- install, project or OAuth configuration, given other settings (the oauth
-- lifecycle block excluded) or other static secrets, or reconnected to another
-- account. A token refresh rewrites only the oauth lifecycle block, the
-- _oauth_* token refs and credential_revision of an OAuth connection, so it does
-- not move. For a connection without OAuth every credential_revision bump does
-- (a catalog secret rotated under the same ref is one).
CREATE FUNCTION public.project_connection_bump_sender_revision() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog
    AS $$
DECLARE
    old_static_refs jsonb;
    new_static_refs jsonb;
BEGIN
    IF NEW.sender_revision <> OLD.sender_revision THEN
        RETURN NEW;
    END IF;
    SELECT COALESCE(jsonb_object_agg(item.key, item.value), '{}'::jsonb)
      INTO old_static_refs
      FROM jsonb_each(COALESCE(OLD.secret_refs -> 'refs', '{}'::jsonb)) AS item
     WHERE item.key NOT LIKE '\_oauth\_%';
    SELECT COALESCE(jsonb_object_agg(item.key, item.value), '{}'::jsonb)
      INTO new_static_refs
      FROM jsonb_each(COALESCE(NEW.secret_refs -> 'refs', '{}'::jsonb)) AS item
     WHERE item.key NOT LIKE '\_oauth\_%';
    IF NEW.enabled IS DISTINCT FROM OLD.enabled
        OR NEW.connection_type IS DISTINCT FROM OLD.connection_type
        OR NEW.extension_install_id IS DISTINCT FROM OLD.extension_install_id
        OR NEW.extension_id IS DISTINCT FROM OLD.extension_id
        OR NEW.project_id IS DISTINCT FROM OLD.project_id
        OR NEW.oauth_configuration_id IS DISTINCT FROM OLD.oauth_configuration_id
        OR NEW.credentials_configuration_id IS DISTINCT FROM OLD.credentials_configuration_id
        OR NEW.oauth_provider_id IS DISTINCT FROM OLD.oauth_provider_id
        OR NEW.oauth_authorization_revision IS DISTINCT FROM OLD.oauth_authorization_revision
        OR (NEW.connection_config - 'oauth') IS DISTINCT FROM (OLD.connection_config - 'oauth')
        OR (NEW.connection_config -> 'oauth' -> 'subject')
            IS DISTINCT FROM (OLD.connection_config -> 'oauth' -> 'subject')
        OR (NEW.connection_config -> 'oauth' -> 'authorization_intent_id')
            IS DISTINCT FROM (OLD.connection_config -> 'oauth' -> 'authorization_intent_id')
        OR (COALESCE(NEW.secret_refs, '{}'::jsonb) - 'refs')
            IS DISTINCT FROM (COALESCE(OLD.secret_refs, '{}'::jsonb) - 'refs')
        OR new_static_refs IS DISTINCT FROM old_static_refs
        OR (NEW.oauth_configuration_id IS NULL
            AND NEW.credential_revision IS DISTINCT FROM OLD.credential_revision)
    THEN
        NEW.sender_revision := OLD.sender_revision + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_project_connections_sender_revision
    BEFORE UPDATE ON public.project_connections
    FOR EACH ROW
    EXECUTE FUNCTION public.project_connection_bump_sender_revision();

-- An OAuth configuration keeps its id across edits, so the system email
-- sender's confirmation records its configuration_revision. Every change to
-- what signs in (client settings, client secrets, provider, provider security)
-- moves the revision, even through a write path that forgot to.
CREATE FUNCTION public.oauth_configuration_bump_revision() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path = pg_catalog
    AS $$
BEGIN
    IF NEW.configuration_revision <= OLD.configuration_revision AND (
        NEW.non_secret_config IS DISTINCT FROM OLD.non_secret_config
        OR NEW.secret_refs IS DISTINCT FROM OLD.secret_refs
        OR NEW.provider_id IS DISTINCT FROM OLD.provider_id
        OR NEW.provider_security_fingerprint IS DISTINCT FROM OLD.provider_security_fingerprint
    ) THEN
        NEW.configuration_revision := OLD.configuration_revision + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_extension_oauth_configurations_revision
    BEFORE UPDATE ON public.extension_oauth_configurations
    FOR EACH ROW
    EXECUTE FUNCTION public.oauth_configuration_bump_revision();

-- A connection type that authenticates as an application may take its client
-- values from one OAuth configuration of its install (credentials_from). The
-- link is its own column: oauth_configuration_id marks a connection that holds
-- its own OAuth grant. No foreign key: a deleted configuration leaves the link
-- in place, and the connection then reports credentials_unavailable.
CREATE INDEX idx_project_connections_credentials_configuration
    ON public.project_connections USING btree (credentials_configuration_id)
    WHERE (credentials_configuration_id IS NOT NULL);

-- Role permissions and the scope of a role assignment (ADR 0076). The permission
-- catalogue is code (core/application/auth/permissions.py); role_permissions records
-- which keys a role holds. Migration 20261120090000_role_permissions.sql writes the
-- system roles: admin holds every permission implicitly and has no rows, operator and
-- viewer hold explicit lists. An assignment may be limited to a workspace, a project or
-- one workflow of a project; this edition refuses such assignments and reads only the
-- global ones. user_roles.role_is_system copies roles.is_system (the trigger fills it,
-- the composite foreign key follows a change of the role) so that one partial unique
-- index allows at most one system role per user and scope.
ALTER TABLE ONLY public.roles
    ADD CONSTRAINT roles_id_is_system_key UNIQUE (id, is_system);

CREATE TABLE public.role_permissions (
    role_id uuid NOT NULL REFERENCES public.roles(id) ON DELETE CASCADE,
    permission_key text NOT NULL
        CHECK (permission_key ~ '^[a-z][a-z_]*(\.[a-z][a-z_]*){1,2}$'::text),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT role_permissions_pkey PRIMARY KEY (role_id, permission_key)
);

ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_workspace_id_fkey FOREIGN KEY (workspace_id)
        REFERENCES public.workspaces(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_project_id_fkey FOREIGN KEY (project_id)
        REFERENCES public.projects(id) ON DELETE CASCADE;
-- A workflow-scoped assignment names a workflow of its project's account; the trigger
-- below fills workflow_account_id (ADR 0020, step C4b; migration
-- 20261205000500_workflow_account_identity.sql makes the same change).
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_workflow_id_fkey FOREIGN KEY (workflow_account_id, workflow_id)
    REFERENCES public.registry_workflows(account_id, workflow_id) ON DELETE CASCADE;
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_workflow_account_check
    CHECK (((workflow_id IS NULL) OR (workflow_account_id IS NOT NULL)));
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_role_is_system_fkey FOREIGN KEY (role_id, role_is_system)
        REFERENCES public.roles(id, is_system) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_workflow_scope_check
        CHECK (workflow_id IS NULL OR project_id IS NOT NULL);

CREATE FUNCTION public.user_roles_copy_role_is_system() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    SELECT r.is_system INTO NEW.role_is_system FROM public.roles AS r WHERE r.id = NEW.role_id;
    NEW.role_is_system := COALESCE(NEW.role_is_system, false);
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_user_roles_role_is_system
    BEFORE INSERT OR UPDATE OF role_id ON public.user_roles
    FOR EACH ROW EXECUTE FUNCTION public.user_roles_copy_role_is_system();

CREATE FUNCTION public.user_roles_copy_workflow_account() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.workflow_id IS NULL THEN
        NEW.workflow_account_id := NULL;
    ELSE
        SELECT p.account_id INTO NEW.workflow_account_id
          FROM public.projects AS p WHERE p.id = NEW.project_id;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_user_roles_workflow_account
    BEFORE INSERT OR UPDATE OF project_id, workflow_id, workflow_account_id ON public.user_roles
    FOR EACH ROW EXECUTE FUNCTION public.user_roles_copy_workflow_account();

-- A project binding takes its project's account when the writer names none, and
-- names a workflow of that account (ADR 0020, step C4b).
CREATE FUNCTION public.project_workflows_copy_account() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.account_id IS NULL THEN
        SELECT p.account_id INTO NEW.account_id FROM public.projects AS p WHERE p.id = NEW.project_id;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_project_workflows_account
    BEFORE INSERT OR UPDATE OF project_id, account_id ON public.project_workflows
    FOR EACH ROW EXECUTE FUNCTION public.project_workflows_copy_account();

ALTER TABLE ONLY public.project_workflows
    ADD CONSTRAINT project_workflows_project_account_fkey FOREIGN KEY (project_id, account_id)
    REFERENCES public.projects(id, account_id) ON DELETE CASCADE;

CREATE UNIQUE INDEX ux_user_roles_one_system_role_per_scope
    ON public.user_roles (user_id, workspace_id, project_id, workflow_id) NULLS NOT DISTINCT
    WHERE role_is_system;
-- End of block: migration 20261120090000_role_permissions.sql.

-- When the owner was reminded that an AI agent connection is about to stop working
-- (ADR 0076 §5): one email per personal agent token or OAuth grant, seven days before
-- its end. Set before the email is sent, so a restart never sends a second one.
-- Migration 20261120140000_agent_expiry_reminders.sql adds the same columns.
ALTER TABLE ONLY public.personal_access_tokens
    ADD COLUMN expiry_reminder_sent_at timestamp with time zone;
ALTER TABLE ONLY public.oauth_grants
    ADD COLUMN expiry_reminder_sent_at timestamp with time zone;

-- Queue-delivery counts (monitoring summary, project overview) without reading
-- jobs.meta. meta is large and toasted (workflow_resume alone can be tens of MB),
-- so a count that reads meta->'queue_delivery' decompresses every job. These two
-- columns copy the two fields the counts need. Stored generated columns are
-- recomputed only by an UPDATE that sets meta, from the value being written, so
-- status and heartbeat updates do not read meta for them (an expression index
-- would). The partial index holds only the jobs a count can include: pending,
-- delivery retrying, unacknowledged dead-lettered, and unacknowledged
-- failed-after-delivery jobs. See core/application/jobs/queue_delivery_queries.py.
-- Migration 20261203120000_jobs_queue_delivery_count_columns.sql adds the same.
ALTER TABLE ONLY public.jobs
    ADD COLUMN meta_queue_delivery_state text
        GENERATED ALWAYS AS (((meta -> 'queue_delivery'::text) ->> 'state'::text)) STORED;
ALTER TABLE ONLY public.jobs
    ADD COLUMN meta_queue_delivery_succeeded text
        GENERATED ALWAYS AS (((meta -> 'queue_delivery'::text) ->> 'delivery_succeeded'::text)) STORED;

CREATE INDEX idx_jobs_queue_delivery_counts ON public.jobs USING btree (project_id)
    WHERE ((deleted_at IS NULL) AND (
        (lower(status) = 'pending'::text)
        OR (meta_queue_delivery_state = 'retrying_delivery'::text)
        OR ((meta_queue_delivery_state = 'dead_lettered'::text) AND (acknowledged_at IS NULL))
        OR ((meta_queue_delivery_succeeded = 'true'::text) AND (acknowledged_at IS NULL)
            AND (lower(status) = ANY (ARRAY['failed'::text, 'max_iterations'::text, 'retryable_interrupted_step'::text])))));

-- Project the fields used before a resume worker reserves a job. The generated
-- expression passes the resume object once, including when it contains a large
-- execution snapshot. The claim object has only the eight scalar fields.
CREATE FUNCTION public.job_workflow_resume_claim_fields(resume jsonb)
RETURNS jsonb
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
SET search_path = pg_catalog
AS $$
    SELECT jsonb_object(ARRAY[
        'state', resume ->> 'state',
        'revision', resume ->> 'revision',
        'retry_not_before', resume ->> 'retry_not_before',
        'lease_expires_at', resume ->> 'lease_expires_at',
        'finalizer_token', resume ->> 'finalizer_token',
        'finalizer_expires_at', resume ->> 'finalizer_expires_at',
        'publish_token', resume ->> 'publish_token',
        'publish_lease_expires_at', resume ->> 'publish_lease_expires_at'
    ]);
$$;

-- Add both stored columns in one ALTER so this migration needs one table rewrite.
ALTER TABLE ONLY public.jobs
    ADD COLUMN meta_workflow_resume_claim jsonb
        GENERATED ALWAYS AS (public.job_workflow_resume_claim_fields(meta -> 'workflow_resume')) STORED,
    ADD COLUMN meta_queue_delivery_dead_lettered_at text
        GENERATED ALWAYS AS ((meta -> 'queue_delivery') ->> 'dead_lettered_at') STORED;
-- Approvers assigned to an Approval step (ADR 0082 section 3a). Core's approval
-- check reads it; only a platform module writes it. No rows for a step means anyone
-- with approvals.decide decides, as before. Rows keep applying after the feature's
-- entitlement ends (ADR 0082 section 4). Removing a user removes their assignment.
-- Migration 20261205000100_approval_assignees_journal.sql adds the same tables.
CREATE TABLE public.approval_step_approvers (
    workflow_id text NOT NULL,
    step_id text NOT NULL,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    account_id uuid DEFAULT '00000000-0000-0000-0000-000000000002'::uuid NOT NULL,
    CONSTRAINT approval_step_approvers_pkey PRIMARY KEY (account_id, workflow_id, step_id, user_id)
);

CREATE INDEX idx_approval_step_approvers_user
    ON public.approval_step_approvers USING btree (user_id);

-- One append-only row per applied approval decision. It has no foreign key to the
-- job or the account: by default its rows are purged with their job, an account
-- entitled to a longer journal retention keeps them past the job, and rows outlive
-- the deletion of their account. Core never updates a row. decided_by_kind
-- 'automation' is a reaction, dispatched command or other caller with no person.
CREATE TABLE public.approval_decision_journal (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL,
    job_id uuid NOT NULL,
    workflow_id text,
    workflow_name text,
    project_id text,
    step_id text,
    step_label text,
    started_by text,
    started_by_display_name text,
    started_at timestamp with time zone,
    decided_by text NOT NULL,
    decided_by_display_name text,
    decided_by_user_id uuid,
    decided_by_kind text NOT NULL
        CHECK (decided_by_kind = ANY (ARRAY['user'::text, 'service_account'::text, 'external'::text, 'automation'::text])),
    external_actor jsonb,
    action text NOT NULL,
    comment text,
    reviewed_values jsonb DEFAULT '{}'::jsonb NOT NULL,
    changed_values jsonb DEFAULT '{}'::jsonb NOT NULL,
    decided_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE INDEX idx_approval_decision_journal_account_decided
    ON public.approval_decision_journal USING btree (account_id, decided_at DESC);
CREATE INDEX idx_approval_decision_journal_account_workflow
    ON public.approval_decision_journal USING btree (account_id, workflow_id);

-- Project-scoped role limits (ADR 0076 section 8, ADR 0082). A row marks a person
-- whose access is limited to the projects that have a project-scoped user_roles
-- row; in each, the effective role is the lower of the global and the scoped role.
-- The marker is durable: deleting the last listed project removes the scoped
-- user_roles rows by cascade but keeps the person limited. Only a platform module
-- writes it; rows keep applying after the feature's entitlement ends.
-- Migration 20261205000200_scoped_role_users.sql makes the same change.
CREATE TABLE public.scoped_role_users (
    user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    account_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    created_by text DEFAULT ''::text NOT NULL
);

CREATE INDEX idx_user_roles_project
    ON public.user_roles USING btree (project_id)
    WHERE (project_id IS NOT NULL);
-- End of block: migration 20261205000200_scoped_role_users.sql.

-- External sign-in (ADR 0083). Core implements no sign-in protocol; platform
-- modules register sign-in methods. An external identity is keyed by issuer and
-- subject within the account it was linked in (one account can never block another
-- account's link), never by an email address, records the sign-in method that
-- verified it and names the one user it signs in. A
-- sign-in attempt of any redirecting method is a single-use state row bound to the
-- browser that started it, with the method's own data encrypted. A session records
-- whether it was issued locally or by external sign-in: the local password and
-- authenticator rules apply only to sessions with auth_method 'local'. Unlinking an
-- identity deletes the sessions it issued.
-- Migration 20261205000300_external_sign_in.sql makes the same change.
CREATE TABLE public.external_identities (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    method text NOT NULL,
    option_key text DEFAULT ''::text NOT NULL,
    issuer text NOT NULL,
    subject text NOT NULL,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    last_login_at timestamp with time zone,
    CONSTRAINT external_identities_account_issuer_subject_key
        UNIQUE (account_id, issuer, subject)
);

CREATE INDEX idx_external_identities_user
    ON public.external_identities USING btree (user_id);

CREATE INDEX idx_external_identities_account
    ON public.external_identities USING btree (account_id);

CREATE TABLE public.external_sign_in_states (
    state_hash text PRIMARY KEY,
    method text NOT NULL,
    option_key text NOT NULL,
    browser_binding_hash text NOT NULL,
    method_data_encrypted text DEFAULT ''::text NOT NULL,
    redirect_uri text NOT NULL,
    return_path text DEFAULT '/'::text NOT NULL,
    link_user_id uuid REFERENCES public.users(id) ON DELETE CASCADE,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL
);

CREATE INDEX idx_external_sign_in_states_expires
    ON public.external_sign_in_states USING btree (expires_at);

ALTER TABLE ONLY public.auth_sessions
    ADD COLUMN auth_method text DEFAULT 'local'::text NOT NULL
        CONSTRAINT auth_sessions_auth_method_check
        CHECK (auth_method = ANY (ARRAY['local'::text, 'external'::text]));

ALTER TABLE ONLY public.auth_sessions
    ADD COLUMN external_identity_id uuid
        REFERENCES public.external_identities(id) ON DELETE CASCADE;

CREATE INDEX idx_auth_sessions_external_identity
    ON public.auth_sessions USING btree (external_identity_id)
    WHERE (external_identity_id IS NOT NULL);
-- End of block: migration 20261205000300_external_sign_in.sql.

-- A step names agents, skills and published blocks of its own account or platform
-- ones (no account); a hook binding and its revisions belong to one project of one
-- account (ADR 0020, step C4c). Migration
-- 20261205000600_registry_same_account_refs.sql makes the same change.
CREATE FUNCTION public.registry_workflow_steps_same_account() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    block text;
BEGIN
    IF COALESCE(NEW.agent_id, '') <> '' AND EXISTS (
        SELECT 1 FROM public.registry_agents AS a
         WHERE a.agent_id = NEW.agent_id
           AND a.account_id IS NOT NULL AND a.account_id <> NEW.account_id
    ) THEN
        RAISE EXCEPTION 'step % names an agent of another account', NEW.step_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF COALESCE(NEW.skill_id, '') <> '' AND EXISTS (
        SELECT 1 FROM public.registry_skills AS s
         WHERE s.skill_id = NEW.skill_id
           AND s.account_id IS NOT NULL AND s.account_id <> NEW.account_id
    ) THEN
        RAISE EXCEPTION 'step % names a skill of another account', NEW.step_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    FOREACH block IN ARRAY ARRAY[
        NEW.block_key,
        NEW.override ->> 'published_block_key',
        NEW.override ->> 'block_key'
    ] LOOP
        IF COALESCE(block, '') <> '' AND EXISTS (
            SELECT 1 FROM public.registry_published_block_contracts AS b
             WHERE b.block_key = block
               AND b.account_id IS NOT NULL AND b.account_id <> NEW.account_id
        ) THEN
            RAISE EXCEPTION 'step % names a published block of another account', NEW.step_id
                USING ERRCODE = 'foreign_key_violation';
        END IF;
    END LOOP;
    RETURN NEW;
END;
$$;
CREATE TRIGGER trg_registry_workflow_steps_same_account
    BEFORE INSERT OR UPDATE OF account_id, agent_id, skill_id, block_key, override
    ON public.registry_workflow_steps
    FOR EACH ROW EXECUTE FUNCTION public.registry_workflow_steps_same_account();

ALTER TABLE ONLY public.registry_workflow_hook_bindings
    ADD CONSTRAINT registry_workflow_hook_bindings_project_account_fkey FOREIGN KEY (project_id, account_id)
    REFERENCES public.projects(id, account_id) ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_workflow_hook_bindings
    ADD CONSTRAINT registry_workflow_hook_bindings_id_scope_key UNIQUE (id, account_id, project_id);
ALTER TABLE ONLY public.registry_workflow_hook_binding_revisions
    ADD CONSTRAINT registry_workflow_hook_binding_revisions_scope_fkey FOREIGN KEY (binding_id, account_id, project_id)
    REFERENCES public.registry_workflow_hook_bindings(id, account_id, project_id) ON DELETE CASCADE;
-- End of block: migration 20261205000600_registry_same_account_refs.sql.

-- Secret backends (ADR 0066 amendment 2026-11-26). A platform module may
-- keep stored-secret values in an external store. A configuration names the
-- backend kind a module registered and its non-secret settings for one account;
-- the backend's credentials never come from this database. A locator maps an
-- account-qualified secret_refs reference to the configuration that keeps its value
-- and the backend's own locator; a reference without one is read locally. A remote
-- value has no secret_refs row and moving it back never deletes it remotely.
-- Migration 20261205000700_secret_backends.sql makes the same change.
CREATE TABLE public.secret_backend_configs (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    backend_kind text NOT NULL CHECK (backend_kind ~ '^[a-z][a-z0-9_.-]{0,63}$' AND backend_kind <> 'local'),
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    non_secret_config jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(non_secret_config) = 'object'),
    enabled boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL,
    CONSTRAINT secret_backend_configs_account_name_key UNIQUE (account_id, name),
    CONSTRAINT secret_backend_configs_id_account_kind_key UNIQUE (id, account_id, backend_kind)
);

CREATE TABLE public.secret_backend_locators (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    ref_key text NOT NULL CHECK (char_length(ref_key) BETWEEN 1 AND 512),
    backend_config_id uuid NOT NULL,
    backend_kind text NOT NULL,
    locator jsonb NOT NULL CHECK (jsonb_typeof(locator) = 'object'),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by text DEFAULT ''::text NOT NULL,
    CONSTRAINT secret_backend_locators_pkey PRIMARY KEY (account_id, ref_key),
    CONSTRAINT secret_backend_locators_config_fkey FOREIGN KEY (backend_config_id, account_id, backend_kind)
        REFERENCES public.secret_backend_configs(id, account_id, backend_kind)
);

CREATE INDEX idx_secret_backend_locators_config
    ON public.secret_backend_locators USING btree (backend_config_id);
-- End of block: migration 20261205000700_secret_backends.sql.

-- Scoped role limits on workspaces, projects and workflows (ADR 0076 section 8a).
-- A limited person's grants are user_roles rows with workspace_id (a whole
-- workspace, its future projects included), project_id (one project) or
-- project_id + workflow_id (chosen workflows of a project). Deleting a workspace
-- or a workflow removes its rows by cascade: both foreign keys get an index.
-- Migration 20261205000800_multilevel_scoped_roles.sql makes the same change.
CREATE INDEX idx_user_roles_workspace
    ON public.user_roles USING btree (workspace_id)
    WHERE (workspace_id IS NOT NULL);

CREATE INDEX idx_user_roles_workflow
    ON public.user_roles USING btree (workflow_account_id, workflow_id)
    WHERE (workflow_id IS NOT NULL);
-- End of block: migration 20261205000800_multilevel_scoped_roles.sql.

-- A workflow, a field and a data contract have a key that is unique only within an
-- account, so every history entry of one names its account (ADR 0020, C5).
-- Migration 20261205000900_account_scoped_registry_ops.sql makes the same change.
ALTER TABLE ONLY public.registry_changelog
    ADD CONSTRAINT registry_changelog_account_keyed_owner_check CHECK (((entity_type <> ALL (ARRAY['workflow'::text, 'field'::text, 'data_contract'::text])) OR (account_id IS NOT NULL)));
-- End of block: migration 20261205000900_account_scoped_registry_ops.sql.

-- Extensions per account (ADR 0020, step C6). An extension's code is installed once
-- per installation: one extension_installs row, in the installation account. Any
-- other account uses that install only after its own administrator enabled it there;
-- the row also keeps that account's non-secret settings. Disabling keeps the row and
-- its settings; uninstalling the code removes every account's row.
-- Migration 20261205001000_extensions_per_account.sql makes the same change.
CREATE UNIQUE INDEX ux_extension_installs_install_extension
    ON public.extension_installs USING btree (install_id, extension_id);

CREATE TABLE public.extension_account_enablements (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    extension_id text NOT NULL,
    install_id text NOT NULL,
    state text DEFAULT 'enabled'::text NOT NULL CHECK (state IN ('enabled', 'disabled')),
    settings_jsonb jsonb DEFAULT '{}'::jsonb NOT NULL CHECK (jsonb_typeof(settings_jsonb) = 'object'),
    enabled_at timestamp with time zone,
    enabled_by text DEFAULT ''::text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by text DEFAULT ''::text NOT NULL,
    CONSTRAINT extension_account_enablements_pkey PRIMARY KEY (account_id, extension_id),
    CONSTRAINT extension_account_enablements_install_fkey FOREIGN KEY (install_id, extension_id)
        REFERENCES public.extension_installs(install_id, extension_id)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX idx_extension_account_enablements_install
    ON public.extension_account_enablements USING btree (install_id, account_id)
    WHERE (state = 'enabled'::text);
-- End of block: migration 20261205001000_extensions_per_account.sql.

-- Published block keys per account (ADR 0020): (owner_key, block_key) is the key, so
-- two accounts may each publish a block with the same key; a platform block (no
-- account) keeps a key no account block uses. Inputs, outputs and runtime
-- dependencies name the block by (block_owner, block_key). Migration
-- 20261205001100_account_scoped_block_keys.sql makes the same change.
ALTER TABLE ONLY public.registry_published_block_contracts
    ADD COLUMN IF NOT EXISTS owner_key text GENERATED ALWAYS AS (COALESCE((account_id)::text, ''::text)) STORED;

ALTER TABLE ONLY public.registry_published_block_inputs
    ADD COLUMN IF NOT EXISTS block_owner text DEFAULT ''::text NOT NULL;

ALTER TABLE ONLY public.registry_published_block_outputs
    ADD COLUMN IF NOT EXISTS block_owner text DEFAULT ''::text NOT NULL;

ALTER TABLE ONLY public.workflow_runtime_dependencies
    ADD COLUMN IF NOT EXISTS block_owner text;

UPDATE public.registry_published_block_inputs AS i
   SET block_owner = b.owner_key
  FROM public.registry_published_block_contracts AS b
 WHERE b.block_key = i.block_key
   AND NOT EXISTS (
       SELECT 1 FROM public.registry_published_block_contracts AS own
        WHERE own.block_key = i.block_key AND own.owner_key = i.block_owner);

UPDATE public.registry_published_block_outputs AS o
   SET block_owner = b.owner_key
  FROM public.registry_published_block_contracts AS b
 WHERE b.block_key = o.block_key
   AND NOT EXISTS (
       SELECT 1 FROM public.registry_published_block_contracts AS own
        WHERE own.block_key = o.block_key AND own.owner_key = o.block_owner);

UPDATE public.workflow_runtime_dependencies AS d
   SET block_owner = b.owner_key
  FROM public.registry_published_block_contracts AS b
 WHERE d.block_key IS NOT NULL
   AND d.block_owner IS NULL
   AND b.block_key = d.block_key
   AND (b.account_id IS NULL OR b.account_id = d.account_id);

UPDATE public.workflow_runtime_dependencies
   SET block_key = NULL
 WHERE block_key IS NOT NULL
   AND block_owner IS NULL;

ALTER TABLE ONLY public.registry_published_block_inputs
    DROP CONSTRAINT IF EXISTS registry_published_block_inputs_block_key_fkey;
ALTER TABLE ONLY public.registry_published_block_inputs
    DROP CONSTRAINT IF EXISTS registry_published_block_inputs_block_fkey;
ALTER TABLE ONLY public.registry_published_block_outputs
    DROP CONSTRAINT IF EXISTS registry_published_block_outputs_block_key_fkey;
ALTER TABLE ONLY public.registry_published_block_outputs
    DROP CONSTRAINT IF EXISTS registry_published_block_outputs_block_fkey;
ALTER TABLE ONLY public.workflow_runtime_dependencies
    DROP CONSTRAINT IF EXISTS workflow_runtime_dependencies_block_key_fkey;
ALTER TABLE ONLY public.workflow_runtime_dependencies
    DROP CONSTRAINT IF EXISTS workflow_runtime_dependencies_block_fkey;
ALTER TABLE ONLY public.registry_published_block_inputs
    DROP CONSTRAINT IF EXISTS registry_published_block_inputs_block_key_field_id_key;
ALTER TABLE ONLY public.registry_published_block_inputs
    DROP CONSTRAINT IF EXISTS registry_published_block_inputs_block_field_key;
ALTER TABLE ONLY public.registry_published_block_outputs
    DROP CONSTRAINT IF EXISTS registry_published_block_outputs_block_key_field_id_key;
ALTER TABLE ONLY public.registry_published_block_outputs
    DROP CONSTRAINT IF EXISTS registry_published_block_outputs_block_field_key;
ALTER TABLE ONLY public.registry_published_block_contracts
    DROP CONSTRAINT IF EXISTS registry_published_block_contracts_pkey;

ALTER TABLE ONLY public.registry_published_block_contracts
    ADD CONSTRAINT registry_published_block_contracts_pkey PRIMARY KEY (owner_key, block_key);
ALTER TABLE ONLY public.registry_published_block_inputs
    ADD CONSTRAINT registry_published_block_inputs_block_field_key UNIQUE (block_owner, block_key, field_id);
ALTER TABLE ONLY public.registry_published_block_outputs
    ADD CONSTRAINT registry_published_block_outputs_block_field_key UNIQUE (block_owner, block_key, field_id);
ALTER TABLE ONLY public.registry_published_block_inputs
    ADD CONSTRAINT registry_published_block_inputs_block_fkey FOREIGN KEY (block_owner, block_key) REFERENCES public.registry_published_block_contracts(owner_key, block_key) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.registry_published_block_outputs
    ADD CONSTRAINT registry_published_block_outputs_block_fkey FOREIGN KEY (block_owner, block_key) REFERENCES public.registry_published_block_contracts(owner_key, block_key) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.workflow_runtime_dependencies
    ADD CONSTRAINT workflow_runtime_dependencies_block_fkey FOREIGN KEY (block_owner, block_key) REFERENCES public.registry_published_block_contracts(owner_key, block_key) ON UPDATE CASCADE ON DELETE CASCADE;
ALTER TABLE ONLY public.workflow_runtime_dependencies
    DROP CONSTRAINT IF EXISTS workflow_runtime_dependencies_block_owner_check;
ALTER TABLE ONLY public.workflow_runtime_dependencies
    ADD CONSTRAINT workflow_runtime_dependencies_block_owner_check CHECK (((block_key IS NULL) OR (block_owner IS NOT NULL)));

CREATE OR REPLACE FUNCTION public.registry_published_block_key_scope() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- Writers of one key queue on a transaction lock, so the second one checks
    -- after the first committed (READ COMMITTED: each statement sees the commits
    -- before it) and two concurrent writers cannot both pass.
    PERFORM pg_advisory_xact_lock(
        hashtextextended('flow-steward:published-block-key:' || NEW.block_key, 0));
    IF EXISTS (
        SELECT 1 FROM public.registry_published_block_contracts AS b
         WHERE b.block_key = NEW.block_key AND b.account_id IS NULL
    ) AND EXISTS (
        SELECT 1 FROM public.registry_published_block_contracts AS b
         WHERE b.block_key = NEW.block_key AND b.account_id IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'published block key % is used by a platform block and an account block', NEW.block_key
            USING ERRCODE = 'unique_violation';
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS trg_registry_published_block_key_scope ON public.registry_published_block_contracts;
CREATE TRIGGER trg_registry_published_block_key_scope
    AFTER INSERT OR UPDATE OF account_id, block_key
    ON public.registry_published_block_contracts
    FOR EACH ROW EXECUTE FUNCTION public.registry_published_block_key_scope();

CREATE OR REPLACE FUNCTION public.registry_workflow_steps_same_account() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
DECLARE
    block text;
BEGIN
    IF COALESCE(NEW.agent_id, '') <> '' AND EXISTS (
        SELECT 1 FROM public.registry_agents AS a
         WHERE a.agent_id = NEW.agent_id
           AND a.account_id IS NOT NULL AND a.account_id <> NEW.account_id
    ) THEN
        RAISE EXCEPTION 'step % names an agent of another account', NEW.step_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;
    IF COALESCE(NEW.skill_id, '') <> '' AND EXISTS (
        SELECT 1 FROM public.registry_skills AS s
         WHERE s.skill_id = NEW.skill_id
           AND s.account_id IS NOT NULL AND s.account_id <> NEW.account_id
    ) THEN
        RAISE EXCEPTION 'step % names a skill of another account', NEW.step_id
            USING ERRCODE = 'foreign_key_violation';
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
-- End of block: migration 20261205001100_account_scoped_block_keys.sql.

-- Roles per account (ADR 0085): the membership carries the person's role in that
-- account, user_roles keeps scoped rows only, and a scope limit is per account.
-- Migration 20261205001200_roles_per_account.sql makes the same change.
ALTER TABLE ONLY public.user_account_memberships
    ADD COLUMN IF NOT EXISTS role_id uuid;

ALTER TABLE ONLY public.user_account_memberships
    DROP CONSTRAINT IF EXISTS user_account_memberships_role_id_fkey;
ALTER TABLE ONLY public.user_account_memberships
    ADD CONSTRAINT user_account_memberships_role_id_fkey FOREIGN KEY (role_id)
        REFERENCES public.roles(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_user_account_memberships_role
    ON public.user_account_memberships USING btree (account_id, role_id);

INSERT INTO public.user_account_memberships (user_id, account_id, is_default)
SELECT
       u.id,
       u.account_id,
       NOT EXISTS (
           SELECT 1 FROM public.user_account_memberships AS d
            WHERE d.user_id = u.id AND d.is_default)
  FROM public.users AS u
  INNER JOIN public.accounts AS a ON u.account_id = a.id
 WHERE u.deleted_at IS NULL
   AND NOT EXISTS (
       SELECT 1 FROM public.user_account_memberships AS m
        WHERE m.user_id = u.id AND m.account_id = u.account_id)
ON CONFLICT (user_id, account_id) DO NOTHING;

UPDATE public.user_account_memberships AS m
   SET role_id = best.role_id
  FROM (
      SELECT DISTINCT ON (ur.user_id)
             ur.user_id,
             ur.role_id
        FROM public.user_roles AS ur
        INNER JOIN public.roles AS r ON ur.role_id = r.id
       WHERE ur.workspace_id IS NULL
         AND ur.project_id IS NULL
         AND ur.workflow_id IS NULL
         AND r.key IN ('admin', 'operator', 'viewer')
       ORDER BY ur.user_id,
                CASE r.key WHEN 'admin' THEN 3 WHEN 'operator' THEN 2 ELSE 1 END DESC
  ) AS best
 WHERE best.user_id = m.user_id
   AND m.role_id IS NULL;

DO $$
DECLARE
    without_role bigint;
    other_global bigint;
BEGIN
    SELECT count(*) INTO without_role
      FROM public.user_account_memberships AS m
      JOIN public.users AS u ON u.id = m.user_id
     WHERE m.role_id IS NULL
       AND u.deleted_at IS NULL;
    SELECT count(*) INTO other_global
      FROM public.user_roles AS ur
      JOIN public.roles AS r ON r.id = ur.role_id
     WHERE ur.workspace_id IS NULL
       AND ur.project_id IS NULL
       AND ur.workflow_id IS NULL
       AND r.key NOT IN ('admin', 'operator', 'viewer');
    RAISE NOTICE 'roles_per_account: % membership(s) of live people have no role (no access); % global row(s) of other roles removed',
        without_role, other_global;
END;
$$;

DELETE FROM public.user_roles AS ur
 WHERE ur.workspace_id IS NULL
   AND ur.project_id IS NULL
   AND ur.workflow_id IS NULL;

ALTER TABLE ONLY public.user_roles
    DROP CONSTRAINT IF EXISTS user_roles_scoped_only_check;
ALTER TABLE ONLY public.user_roles
    ADD CONSTRAINT user_roles_scoped_only_check
        CHECK (((workspace_id IS NOT NULL) OR (project_id IS NOT NULL) OR (workflow_id IS NOT NULL)));

ALTER TABLE ONLY public.scoped_role_users
    DROP CONSTRAINT IF EXISTS scoped_role_users_pkey;
ALTER TABLE ONLY public.scoped_role_users
    ADD CONSTRAINT scoped_role_users_pkey PRIMARY KEY (user_id, account_id);
-- End of block: migration 20261205001200_roles_per_account.sql.

-- Invitations to join an account (ADR 0085, consent): a person outside the accounts
-- an administrator manages becomes a member only when they accept with the single-use
-- link of the invitation (token_hash is its SHA-256). invited_email is the address as
-- typed, for the administrators' list; user_id is the person who answered it.
-- Migration 20261205001300_account_invitations.sql makes the same change.
CREATE TABLE IF NOT EXISTS public.account_invitations (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    invited_email text NOT NULL,
    user_id uuid REFERENCES public.users(id) ON DELETE SET NULL,
    role text NOT NULL,
    invited_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    token_hash text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    CONSTRAINT account_invitations_token_hash_key UNIQUE (token_hash),
    CONSTRAINT account_invitations_email_check
        CHECK (invited_email <> '' AND length(invited_email) <= 320),
    CONSTRAINT account_invitations_token_hash_check CHECK (length(token_hash) = 64),
    CONSTRAINT account_invitations_role_check
        CHECK (role IN ('admin', 'operator', 'viewer')),
    CONSTRAINT account_invitations_status_check
        CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled')),
    CONSTRAINT account_invitations_lifetime_check CHECK (expires_at > created_at)
);

CREATE UNIQUE INDEX IF NOT EXISTS account_invitations_pending_key
    ON public.account_invitations USING btree (account_id, lower(invited_email))
    WHERE status = 'pending';
-- End of block: migration 20261205001300_account_invitations.sql.

-- Requests to install an extension (ADR 0084, "Requesting an extension"): an account
-- administrator of a company account asks the installation administrator to install
-- one catalog extension; installing it enables it for that account. extension_id is
-- the catalog id; extension_name is the catalog name when the request was made, for
-- the installation administrator's list. One pending request per account and
-- extension; approved, declined and cancelled requests are kept as the record.
-- Migration 20261205001400_extension_install_requests.sql makes the same change.
CREATE TABLE IF NOT EXISTS public.extension_install_requests (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    extension_id text NOT NULL,
    extension_name text DEFAULT ''::text NOT NULL,
    requested_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    note text DEFAULT ''::text NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    decided_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    decided_at timestamp with time zone,
    decline_reason text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT extension_install_requests_extension_id_check
        CHECK (extension_id <> '' AND length(extension_id) <= 200),
    CONSTRAINT extension_install_requests_extension_name_check
        CHECK (length(extension_name) <= 200),
    CONSTRAINT extension_install_requests_note_check CHECK (length(note) <= 500),
    CONSTRAINT extension_install_requests_decline_reason_check
        CHECK (length(decline_reason) <= 500),
    CONSTRAINT extension_install_requests_status_check
        CHECK (status IN ('pending', 'approved', 'declined', 'cancelled')),
    CONSTRAINT extension_install_requests_decided_check
        CHECK ((status = 'pending') = (decided_at IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS extension_install_requests_pending_key
    ON public.extension_install_requests USING btree (account_id, extension_id)
    WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS idx_extension_install_requests_account
    ON public.extension_install_requests USING btree (account_id, created_at);
-- End of block: migration 20261205001400_extension_install_requests.sql.

-- The company owner (ADR 0085, "Company owner"): one person per account, a member with
-- the admin role there, who keeps the ultimate rights. The first active administrator
-- of an account becomes its owner (the trigger); an existing account got its earliest
-- active administrator membership. Offers to transfer ownership wait for the
-- recipient's answer in account_owner_transfers.
-- Migration 20261205001500_account_owner.sql makes the same change.
ALTER TABLE ONLY public.accounts
    ADD COLUMN IF NOT EXISTS owner_user_id uuid REFERENCES public.users(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_accounts_owner_user
    ON public.accounts USING btree (owner_user_id)
    WHERE owner_user_id IS NOT NULL;

UPDATE public.accounts AS a
   SET owner_user_id = first_admin.user_id
  FROM (
      SELECT DISTINCT ON (m.account_id)
             m.account_id,
             m.user_id
        FROM public.user_account_memberships AS m
        INNER JOIN public.roles AS r ON m.role_id = r.id
        INNER JOIN public.users AS u ON m.user_id = u.id
       WHERE r.key = 'admin' AND u.is_active AND u.deleted_at IS NULL
       ORDER BY m.account_id, m.created_at, u.created_at, u.id
  ) AS first_admin
 WHERE a.id = first_admin.account_id AND a.owner_user_id IS NULL;

CREATE OR REPLACE FUNCTION public.accounts_first_admin_becomes_owner() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.role_id IS NOT NULL AND EXISTS (
        SELECT 1
          FROM public.roles AS r
          JOIN public.users AS u ON u.id = NEW.user_id
         WHERE r.id = NEW.role_id
           AND r.key = 'admin'
           AND u.is_active
           AND u.deleted_at IS NULL
    ) THEN
        UPDATE public.accounts
           SET owner_user_id = NEW.user_id
         WHERE id = NEW.account_id AND owner_user_id IS NULL;
    END IF;
    RETURN NULL;
END;
$$;
DROP TRIGGER IF EXISTS trg_user_account_memberships_first_admin_owner
    ON public.user_account_memberships;
CREATE TRIGGER trg_user_account_memberships_first_admin_owner
    AFTER INSERT OR UPDATE OF role_id ON public.user_account_memberships
    FOR EACH ROW EXECUTE FUNCTION public.accounts_first_admin_becomes_owner();

CREATE TABLE IF NOT EXISTS public.account_owner_transfers (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    from_user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    to_user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    status text DEFAULT 'pending'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    decided_at timestamp with time zone,
    CONSTRAINT account_owner_transfers_people_check CHECK (from_user_id <> to_user_id),
    CONSTRAINT account_owner_transfers_status_check
        CHECK (status IN ('pending', 'accepted', 'declined', 'cancelled')),
    CONSTRAINT account_owner_transfers_decided_check
        CHECK ((status = 'pending') = (decided_at IS NULL)),
    CONSTRAINT account_owner_transfers_lifetime_check CHECK (expires_at > created_at)
);

CREATE UNIQUE INDEX IF NOT EXISTS account_owner_transfers_pending_key
    ON public.account_owner_transfers USING btree (account_id)
    WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS idx_account_owner_transfers_recipient
    ON public.account_owner_transfers USING btree (to_user_id)
    WHERE status = 'pending';
-- End of block: migration 20261205001500_account_owner.sql.

-- Admission facts survive job deletion for the duration of the rate window.
CREATE TABLE public.workflow_launch_admissions (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    job_id uuid NOT NULL,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    accepted_at timestamp with time zone NOT NULL
);

CREATE INDEX idx_workflow_launch_admissions_account_time
    ON public.workflow_launch_admissions (account_id, accepted_at DESC);

CREATE INDEX idx_jobs_account_pending_launches
    ON public.jobs (account_id, task_source)
    WHERE status IN ('pending', 'queued')
        AND NULLIF(worker_id, '') IS NULL
        AND deleted_at IS NULL;

-- Account-scoped storage quota accounting and deployment inventory readiness.
CREATE TABLE IF NOT EXISTS public.account_storage_inventory (
    account_id uuid PRIMARY KEY REFERENCES public.accounts(id) ON DELETE CASCADE,
    reconciled_at timestamp with time zone NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.account_storage_objects (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    storage_key text NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    state text NOT NULL CHECK (state IN ('reserved', 'committed', 'closed')),
    PRIMARY KEY (account_id, storage_key),
    UNIQUE (storage_key),
    CHECK (octet_length(storage_key) BETWEEN 1 AND 1024)
);

CREATE INDEX IF NOT EXISTS idx_account_storage_objects_active
    ON public.account_storage_objects (account_id, state) INCLUDE (size_bytes)
    WHERE state IN ('reserved', 'committed');

CREATE TABLE public.generated_result_cleanup_intents (
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    artifact_id text NOT NULL,
    job_id uuid NOT NULL,
    project_id uuid NOT NULL,
    object_key text NOT NULL,
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    confirmation text NOT NULL CHECK (confirmation ~ '^[0-9a-f]{64}$'),
    requested_at timestamp with time zone NOT NULL DEFAULT now(),
    completed_at timestamp with time zone,
    PRIMARY KEY (account_id, artifact_id)
);

-- Agents, skills and tools keyed by owner (ADR 0084, section 11), step one: owner_key
-- joins the key, rows that name an agent, skill or tool name its owner, an id is a
-- platform id or an account id, and one statement never reaches one id in two accounts.
-- Migration 20261214110000_registry_owner_keys.sql makes the same change.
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
-- End of block: migration 20261214110000_registry_owner_keys.sql.

-- Agents, skills and tools keyed by owner (ADR 0084, section 11), step two: the id
-- is no longer unique across the installation, so two accounts may use the same id.
-- Migration 20261214120000_registry_ids_per_account.sql makes the same change.
ALTER TABLE ONLY public.registry_agents DROP CONSTRAINT IF EXISTS registry_agents_agent_id_key;
ALTER TABLE ONLY public.registry_skills DROP CONSTRAINT IF EXISTS registry_skills_skill_id_key;
ALTER TABLE ONLY public.registry_tools DROP CONSTRAINT IF EXISTS registry_tools_tool_id_key;

CREATE INDEX IF NOT EXISTS idx_registry_agents_agent_id ON public.registry_agents USING btree (agent_id);
CREATE INDEX IF NOT EXISTS idx_registry_skills_skill_id ON public.registry_skills USING btree (skill_id);
CREATE INDEX IF NOT EXISTS idx_registry_tools_tool_id ON public.registry_tools USING btree (tool_id);
-- End of block: migration 20261214120000_registry_ids_per_account.sql.

-- In-app delivery (the bell): one more channel of the notification model, recorded
-- in notification_delivery_logs with its recipient and account and no project.
-- Migration 20261215120000_notification_in_app_delivery.sql makes the same change.
ALTER TABLE public.notification_delivery_logs ALTER COLUMN project_id DROP NOT NULL;

ALTER TABLE public.notification_delivery_logs
    ADD COLUMN IF NOT EXISTS account_id uuid REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE public.notification_delivery_logs
    ADD COLUMN IF NOT EXISTS recipient_user_id uuid REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE public.notification_delivery_logs
    ADD COLUMN IF NOT EXISTS read_at timestamp with time zone;

ALTER TABLE public.notification_delivery_logs
    DROP CONSTRAINT IF EXISTS notification_delivery_logs_target_check;

ALTER TABLE public.notification_delivery_logs
    ADD CONSTRAINT notification_delivery_logs_target_check CHECK (
        project_id IS NOT NULL OR (recipient_user_id IS NOT NULL AND account_id IS NOT NULL)
    );

CREATE INDEX IF NOT EXISTS idx_notification_delivery_logs_recipient
    ON public.notification_delivery_logs USING btree (recipient_user_id, account_id, created_at DESC)
    WHERE recipient_user_id IS NOT NULL;
-- End of block: migration 20261215120000_notification_in_app_delivery.sql.

-- Place roles (ADR 0076 section 8c). A place role is a named set of place-level
-- permissions that belongs to one account: roles.account_id names the account, and
-- role_permissions holds its keys. System roles keep account_id NULL and are never a
-- place role. A place role is held only through a grant on a place (a workspace, a
-- project or a workflow) or through the role a scope limit gives the whole account
-- (scoped_role_users.account_role_id); it is never a membership role. Removing the
-- account removes its place roles; removing a place role removes its grants and
-- clears a whole-account role that named it, which only narrows access.
-- Migration 20261215130000_place_roles.sql makes the same change.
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
-- End of block: migration 20261215130000_place_roles.sql.

-- The places of a workflow (ADR 0076 section 8c): the projects it is linked to. A
-- person limited to places may change a workflow through a role of a place only while
-- every one of those projects is theirs, checked under a transaction advisory lock on
-- the workflow. A link that becomes live (a new one, or a deleted one brought back)
-- takes the same lock first, so a new place is added only before that check or after
-- the change commits. The lock is tried for about five seconds, then the link fails
-- closed (SQLSTATE 55P03). Removing a link takes no lock: it only narrows.
-- Migration 20261215140000_workflow_places_lock.sql makes the same change.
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
-- End of block: migration 20261215140000_workflow_places_lock.sql.

-- Every account installs its own extensions (ADR 0084 section 12, 2026-12-23): a
-- scanned bundle row and a release snapshot belong to one account, so two accounts may
-- each have the same extension, in the same or another version. The per-account
-- enablement of an installation install (extension_account_enablements, ADR 0020 C6)
-- is no longer read or written; the table stays until a later release drops it.
-- Migration 20261223180000_extensions_installed_per_account.sql makes the same change
-- and moves every enablement into an install of the account's own.
ALTER TABLE ONLY public.extension_bundles
    DROP CONSTRAINT IF EXISTS extension_bundles_extension_key_key;
ALTER TABLE ONLY public.extension_bundles
    ADD CONSTRAINT extension_bundles_extension_key_account_key UNIQUE (extension_key, account_id);
ALTER TABLE ONLY public.extension_releases
    DROP CONSTRAINT IF EXISTS extension_releases_extension_id_release_version_source_kind_source_re_key;
DROP INDEX IF EXISTS public.ux_extension_releases_source_snapshot;
CREATE UNIQUE INDEX ux_extension_releases_account_source_snapshot
    ON public.extension_releases USING btree
    (extension_id, release_version, source_kind, source_ref, descriptor_sha256, account_id);
COMMENT ON TABLE public.extension_account_enablements IS
    'Deprecated (ADR 0084 section 12): every account installs its own extensions.';
-- End of block: migration 20261223180000_extensions_installed_per_account.sql.
