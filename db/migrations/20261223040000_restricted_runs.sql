-- Migration: restricted_runs
-- transaction: true

-- A run that used a knowledge base which not everybody can read (ADR 0086 section 4). Only
-- administrators see more of it than its status, its declared result and its review fields.
ALTER TABLE public.jobs ADD COLUMN IF NOT EXISTS restricted boolean DEFAULT false NOT NULL;
