-- Migration: delete_unread_domain_event_outbox_rows
-- transaction: true

-- Received job events and events emitted by extensions used to leave a second copy
-- in the outbox. No worker claims those event types, so the copies stayed pending
-- and kept their message content. The application no longer writes them.
--
-- Only the two event types below have a worker. Their pending rows are real work
-- and stay. Rows that are already published or failed are not touched.
DELETE FROM public.domain_event_outbox
 WHERE status = 'pending'
   AND event_type NOT IN (
       'job.terminal.memory_curation_requested',
       'workflow_knowledge_sync_requested'
   );
