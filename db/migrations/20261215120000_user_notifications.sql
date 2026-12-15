-- Migration: user_notifications
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- Personal in-app notifications. One row is one message to one person about one
-- company (account): a person sees only their own rows of the company they work in
-- now. kind names what happened; title and body are the text shown; link is a
-- same-origin path in the product (checked by the application). read_at is set when
-- the person reads it. The retention pass deletes read rows after 90 days and every
-- row after 365 days.
--
-- Every statement is safe to run again. The DDL is the end of
-- db/schema/001_schema_part_12.sql.

CREATE TABLE IF NOT EXISTS public.user_notifications (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    account_id uuid NOT NULL REFERENCES public.accounts(id) ON DELETE CASCADE,
    kind text NOT NULL,
    title text NOT NULL,
    body text DEFAULT ''::text NOT NULL,
    link text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    read_at timestamp with time zone,
    CONSTRAINT user_notifications_kind_check CHECK (kind <> '' AND length(kind) <= 100),
    CONSTRAINT user_notifications_title_check CHECK (title <> '' AND length(title) <= 300),
    CONSTRAINT user_notifications_body_check CHECK (length(body) <= 2000),
    CONSTRAINT user_notifications_link_check CHECK (link IS NULL OR length(link) <= 2000)
);

CREATE INDEX IF NOT EXISTS idx_user_notifications_owner
    ON public.user_notifications USING btree (user_id, account_id, read_at, created_at DESC);
