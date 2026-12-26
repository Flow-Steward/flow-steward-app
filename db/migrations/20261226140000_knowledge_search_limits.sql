-- Migration: knowledge_search_limits
-- transaction: true

ALTER TABLE public.knowledge_bases
    ADD COLUMN IF NOT EXISTS passage_chars integer DEFAULT 1500 NOT NULL CHECK (passage_chars BETWEEN 300 AND 3000);
ALTER TABLE public.knowledge_bases
    ADD COLUMN IF NOT EXISTS context_chars integer DEFAULT 2500 NOT NULL CHECK (context_chars BETWEEN passage_chars AND 12000);
