-- Migration: content_extension_kind
-- transaction: true

-- An extension that ships only content: files the platform reads, and no program to run.
ALTER TABLE public.extension_bundles
    DROP CONSTRAINT IF EXISTS extension_bundles_kind_check;
ALTER TABLE public.extension_bundles
    ADD CONSTRAINT extension_bundles_kind_check
    CHECK (kind = ANY (ARRAY['task_provider'::text, 'notification_provider'::text, 'tool_provider'::text, 'content'::text]));
