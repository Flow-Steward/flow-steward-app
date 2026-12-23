-- Migration: knowledge_sync_rows_set
-- transaction: true

-- Which set the rows of a loaded file belong to, so that the file that replaces it, such as the
-- price list of the next month, may continue their cards (ADR 0086 section 12).
ALTER TABLE public.knowledge_sync_records ADD COLUMN IF NOT EXISTS rows_set text;
