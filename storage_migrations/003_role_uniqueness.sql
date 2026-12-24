CREATE UNIQUE INDEX IF NOT EXISTS roles_one_active_global_user
ON roles(telegram_id)
WHERE role='user' AND scope_type='global' AND scope_id='' AND revoked_at IS NULL;
