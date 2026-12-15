-- Migration: notification_in_app_delivery
-- Flow Steward post-1.0 SQL migration.
--
-- Write SQL statements only. Do NOT add explicit transaction-control
-- statements; the runner manages transactions and records this migration
-- in public.platform_schema_migrations after it succeeds.
--
-- transaction: true

-- In-app delivery: the bell is one more channel of the notification model. A
-- delivery to one person of one company (account) is a row of
-- notification_delivery_logs like every other delivery: event_type names what
-- happened, request_jsonb holds the title, body and same-origin link shown,
-- status is 'delivered' and read_at is set when the person reads it. Such a row
-- names its recipient and account and has no project; a project delivery keeps
-- its project. The partial index serves only these rows, so the bell never reads
-- the project deliveries. The retention pass deletes read in-app rows after 90
-- days and every in-app row after 365 days.
--
-- Every statement is safe to run again. The DDL is the end of
-- db/schema/001_schema_part_12.sql.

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
