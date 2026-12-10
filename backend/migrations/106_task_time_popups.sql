-- Время срока задач и поручений (пусто — 17:00 МСК) и всплывающие окна уведомлений о задачах и поручениях.
ALTER TABLE work_tasks ADD COLUMN IF NOT EXISTS due_time VARCHAR(5) NOT NULL DEFAULT '';
ALTER TABLE assignments ADD COLUMN IF NOT EXISTS due_time VARCHAR(5) NOT NULL DEFAULT '';
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS popup BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS popup_closed_at TIMESTAMPTZ;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS popup_snooze_until TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS ix_notifications_popup_open ON notifications (user_id, at) WHERE popup AND popup_closed_at IS NULL AND read_at IS NULL;
