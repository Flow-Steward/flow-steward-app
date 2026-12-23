-- Migration: extensions_installed_per_account
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Every account installs its own extensions (ADR 0084 section 12, 2026-12-23).
--
-- 1. Schema (the same block is at the end of db/schema/001_schema_part_12.sql): a
--    scanned bundle row and a release snapshot belong to one account, so two accounts
--    may each have the same extension, in the same or another version.
-- 2. Data: an account that used an installation install through an
--    extension_account_enablements row gets its own install of the same release:
--    install, release, artifact snapshots, registry projections, entitlement and the
--    bundle, version and enabled rows, with every path moved into the account's own
--    tree (<root>/.accounts/<account_id>/.releases/...). Its own references to the
--    installation install (connections, extension state, provider sources, usage,
--    effects, OAuth rows, registry anchors, runtime dependencies) are moved to its
--    install. An enablement that was turned off gives a disabled install. The
--    application then copies the release directory into the account's tree when it
--    starts (core/infrastructure/extension_runtime/account_tree_maintenance.py).
--    The migrated enablement rows are deleted; the table stays, unused (deprecated).
--
-- Safe to run again: an account that already has its own install of the extension is
-- skipped, and every id is derived from the account and the installation install.

ALTER TABLE ONLY public.extension_bundles
    DROP CONSTRAINT IF EXISTS extension_bundles_extension_key_key;
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
         WHERE conname = 'extension_bundles_extension_key_account_key'
           AND conrelid = 'public.extension_bundles'::regclass
    ) THEN
        ALTER TABLE ONLY public.extension_bundles
            ADD CONSTRAINT extension_bundles_extension_key_account_key
                UNIQUE (extension_key, account_id);
    END IF;
END;
$$;

ALTER TABLE ONLY public.extension_releases
    DROP CONSTRAINT IF EXISTS extension_releases_extension_id_release_version_source_kind_source_re_key;
DROP INDEX IF EXISTS public.ux_extension_releases_source_snapshot;
CREATE UNIQUE INDEX IF NOT EXISTS ux_extension_releases_account_source_snapshot
    ON public.extension_releases USING btree
    (extension_id, release_version, source_kind, source_ref, descriptor_sha256, account_id);
COMMENT ON TABLE public.extension_account_enablements IS
    'Deprecated (ADR 0084 section 12): every account installs its own extensions.';

DO $$
DECLARE
    enablement record;
    main_install public.extension_installs%ROWTYPE;
    main_release public.extension_releases%ROWTYPE;
    main_bundle public.extension_bundles%ROWTYPE;
    old_prefix text;
    new_prefix text;
    new_install_id text;
    new_release_id text;
    new_bundle_id uuid;
    new_state text;
    version_row record;
    version_map jsonb;
BEGIN
    IF to_regclass('public.extension_account_enablements') IS NULL THEN
        RETURN;
    END IF;
    FOR enablement IN
        SELECT ae.account_id, ae.extension_id, ae.install_id, ae.state, ae.settings_jsonb
          FROM public.extension_account_enablements AS ae
         ORDER BY ae.account_id, ae.extension_id
    LOOP
        SELECT * INTO main_install FROM public.extension_installs
         WHERE install_id = enablement.install_id AND extension_id = enablement.extension_id;
        IF NOT FOUND OR main_install.account_id = enablement.account_id THEN
            DELETE FROM public.extension_account_enablements
             WHERE account_id = enablement.account_id AND extension_id = enablement.extension_id;
            CONTINUE;
        END IF;
        IF EXISTS (
            SELECT 1 FROM public.extension_installs
             WHERE account_id = enablement.account_id AND extension_id = enablement.extension_id
        ) THEN
            DELETE FROM public.extension_account_enablements
             WHERE account_id = enablement.account_id AND extension_id = enablement.extension_id;
            CONTINUE;
        END IF;
        SELECT * INTO main_release FROM public.extension_releases
         WHERE release_id = main_install.release_id;
        IF NOT FOUND
           OR COALESCE(main_release.descriptor_jsonb->>'bundle_root', '')
              !~ '/\.releases/[^/]+/[^/]+$' THEN
            RAISE NOTICE 'extension % of account % keeps its enablement: its release is not a '
                'managed release directory', enablement.extension_id, enablement.account_id;
            CONTINUE;
        END IF;
        old_prefix := regexp_replace(
            main_release.descriptor_jsonb->>'bundle_root', '/\.releases/[^/]+/[^/]+$', ''
        ) || '/.releases/';
        new_prefix := left(old_prefix, length(old_prefix) - length('.releases/'))
            || '.accounts/' || enablement.account_id::text || '/.releases/';
        new_install_id := 'pi_' || left(
            md5('account-install|' || enablement.account_id::text || '|' || main_install.install_id),
            24
        );
        new_state := CASE
            WHEN enablement.state = 'enabled' AND main_install.state = 'active' THEN 'active'
            ELSE 'disabled'
        END;

        -- Bundle, versions and the enabled row of the account (the scan's records).
        version_map := '{}'::jsonb;
        new_bundle_id := NULL;
        SELECT * INTO main_bundle FROM public.extension_bundles
         WHERE extension_key = enablement.extension_id AND account_id = main_install.account_id;
        IF FOUND THEN
            new_bundle_id := md5('account-bundle|' || enablement.account_id::text || '|'
                || main_bundle.id::text)::uuid;
            INSERT INTO public.extension_bundles
            SELECT * FROM jsonb_populate_record(
                NULL::public.extension_bundles,
                replace(to_jsonb(main_bundle)::text, old_prefix, new_prefix)::jsonb
                    || jsonb_build_object('id', new_bundle_id,
                                          'account_id', enablement.account_id)
            )
            ON CONFLICT DO NOTHING;
            FOR version_row IN
                SELECT * FROM public.extension_versions WHERE bundle_id = main_bundle.id
            LOOP
                version_map := version_map || jsonb_build_object(
                    version_row.id::text,
                    md5('account-version|' || enablement.account_id::text || '|'
                        || version_row.id::text)::uuid::text
                );
                INSERT INTO public.extension_versions
                SELECT * FROM jsonb_populate_record(
                    NULL::public.extension_versions,
                    replace(to_jsonb(version_row)::text, old_prefix, new_prefix)::jsonb
                        || jsonb_build_object('id', version_map->>(version_row.id::text),
                                              'bundle_id', new_bundle_id)
                )
                ON CONFLICT DO NOTHING;
            END LOOP;
            INSERT INTO public.enabled_extensions
                (bundle_id, version_id, enabled, config_jsonb, account_id, required_scopes_jsonb)
            SELECT new_bundle_id, (version_map->>(ee.version_id::text))::uuid,
                   new_state = 'active', ee.config_jsonb
                       || jsonb_build_object('account_id', enablement.account_id::text),
                   enablement.account_id, ee.required_scopes_jsonb
              FROM public.enabled_extensions AS ee
             WHERE ee.bundle_id = main_bundle.id
               AND version_map ? (ee.version_id::text)
            ON CONFLICT DO NOTHING;
        END IF;

        -- The release: a scan release keeps its id equal to its version's id.
        new_release_id := COALESCE(
            version_map->>(main_release.release_id),
            'pr_' || left(md5('account-release|' || enablement.account_id::text || '|'
                || main_release.release_id), 24)
        );
        INSERT INTO public.extension_releases
        SELECT * FROM jsonb_populate_record(
            NULL::public.extension_releases,
            replace(to_jsonb(main_release)::text, old_prefix, new_prefix)::jsonb
                || jsonb_build_object('release_id', new_release_id,
                                      'account_id', enablement.account_id)
        )
        ON CONFLICT DO NOTHING;
        INSERT INTO public.extension_artifact_snapshots
        SELECT r.*
          FROM public.extension_artifact_snapshots AS s,
               LATERAL jsonb_populate_record(
                   NULL::public.extension_artifact_snapshots,
                   to_jsonb(s) || jsonb_build_object(
                       'snapshot_id', md5('account-snapshot|' || enablement.account_id::text
                           || '|' || s.snapshot_id::text)::uuid,
                       'release_id', new_release_id)
               ) AS r
         WHERE s.release_id = main_release.release_id
        ON CONFLICT DO NOTHING;

        -- The install, with the account's own non-secret settings.
        INSERT INTO public.extension_installs
        SELECT * FROM jsonb_populate_record(
            NULL::public.extension_installs,
            replace(to_jsonb(main_install)::text, old_prefix, new_prefix)::jsonb
                || jsonb_build_object(
                    'install_id', new_install_id,
                    'account_id', enablement.account_id,
                    'release_id', new_release_id,
                    'visibility', 'account',
                    'state', new_state,
                    'installed_at', now(),
                    'disabled_at', CASE WHEN new_state = 'disabled' THEN now() END,
                    'config_jsonb', main_install.config_jsonb
                        || COALESCE(enablement.settings_jsonb, '{}'::jsonb)
                )
        );
        INSERT INTO public.extension_entitlements
        SELECT r.*
          FROM public.extension_entitlements AS en,
               LATERAL jsonb_populate_record(
                   NULL::public.extension_entitlements,
                   to_jsonb(en) || jsonb_build_object(
                       'entitlement_id', 'ent_' || left(md5('account-entitlement|'
                           || enablement.account_id::text || '|' || en.entitlement_id), 24),
                       'install_id', new_install_id,
                       'account_id', enablement.account_id)
               ) AS r
         WHERE en.install_id = main_install.install_id
        ON CONFLICT DO NOTHING;
        INSERT INTO public.extension_registry_projections
        SELECT r.*
          FROM public.extension_registry_projections AS p,
               LATERAL jsonb_populate_record(
                   NULL::public.extension_registry_projections,
                   to_jsonb(p) || jsonb_build_object(
                       'projection_id', md5('account-projection|' || enablement.account_id::text
                           || '|' || p.projection_id::text)::uuid,
                       'account_id', enablement.account_id,
                       'install_id', new_install_id,
                       'release_id', new_release_id,
                       'is_active', p.is_active AND new_state = 'active')
               ) AS r
         WHERE p.install_id = main_install.install_id
           AND p.release_id = main_install.release_id
        ON CONFLICT DO NOTHING;

        -- The account's own references to the installation install.
        UPDATE public.project_connections SET extension_install_id = new_install_id
         WHERE account_id = enablement.account_id
           AND extension_install_id = main_install.install_id;
        UPDATE public.extension_project_state SET extension_install_id = new_install_id
         WHERE account_id = enablement.account_id
           AND extension_install_id = main_install.install_id;
        UPDATE public.llm_provider_sources SET extension_install_id = new_install_id
         WHERE account_id = enablement.account_id
           AND extension_install_id = main_install.install_id;
        UPDATE public.extension_usage_events SET install_id = new_install_id
         WHERE account_id = enablement.account_id AND install_id = main_install.install_id;
        UPDATE public.external_effects SET extension_install_id = new_install_id
         WHERE account_id = enablement.account_id
           AND extension_install_id = main_install.install_id;
        UPDATE public.workflow_wait_events SET extension_install_id = new_install_id
         WHERE account_id = enablement.account_id
           AND extension_install_id = main_install.install_id;
        UPDATE public.workflow_runtime_dependencies SET install_id = new_install_id
         WHERE account_id = enablement.account_id AND install_id = main_install.install_id;
        UPDATE public.workflow_connection_slot_choices SET source_install_id = new_install_id
         WHERE account_id = enablement.account_id
           AND source_install_id = main_install.install_id;
        UPDATE public.registry_workflows SET derived_from_ref = new_install_id
         WHERE account_id = enablement.account_id
           AND derived_from_kind = 'extension_install'
           AND derived_from_ref = main_install.install_id;

        DELETE FROM public.extension_account_enablements
         WHERE account_id = enablement.account_id AND extension_id = enablement.extension_id;
    END LOOP;
END;
$$;
