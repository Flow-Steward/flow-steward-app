-- Migration: knowledge_file_senders
-- transaction: true

-- Who sent content that a file already had: they have the document, so they may name it on a
-- card (ADR 0086 section 5).
ALTER TABLE public.knowledge_files
    ADD COLUMN IF NOT EXISTS sent_by text[] DEFAULT '{}'::text[] NOT NULL;
