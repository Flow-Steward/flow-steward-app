-- Migration: knowledge_permissions
-- transaction: true

-- ADR 0086 §2: everyone reads the knowledge bases open to them and operators prepare
-- drafts. knowledge.publish and knowledge.manage are the admin's, who holds the whole
-- catalogue implicitly and has no rows here.
INSERT INTO public.role_permissions (role_id, permission_key)
SELECT r.id, granted.permission_key
FROM (
    VALUES
        ('viewer', 'knowledge.read'),
        ('operator', 'knowledge.read'),
        ('operator', 'knowledge.draft')
) AS granted (role_key, permission_key)
JOIN public.roles AS r ON r.key = granted.role_key
ON CONFLICT (role_id, permission_key) DO NOTHING;
