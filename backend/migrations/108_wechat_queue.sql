-- Этап C: дублирование уведомлений о задачах и поручениях в WeChat (через приложение WeCom).
-- Копия ставится в очередь (channel = 'wecom', status = 'pending') и уходит через send_after — по умолчанию через 15 минут,
-- если уведомление в CRM (parent_id) так и не прочитано и окно не закрыто; просрочка — сразу. attempts — повторы при сбое.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS send_after TIMESTAMPTZ;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS parent_id VARCHAR(36);
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS ix_notifications_wecom_pending ON notifications (send_after) WHERE channel = 'wecom' AND status = 'pending';
