-- Напоминания о сроках задач и поручений (этап B): стандартные (за день в 9:00, за час, в срок, при просрочке) отмечаются
-- после отправки — по одной на срок; свои напоминания сотрудника (custom) и «не напоминать» (off) — по задаче.
CREATE TABLE IF NOT EXISTS task_reminders (
    id VARCHAR(36) PRIMARY KEY,
    obj_kind VARCHAR(16) NOT NULL,
    obj_id VARCHAR(36) NOT NULL,
    user_id VARCHAR(36) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    due_key VARCHAR(20) NOT NULL DEFAULT '',
    remind_at TIMESTAMPTZ,
    sent_at TIMESTAMPTZ,
    note VARCHAR(200) NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_task_reminders_obj ON task_reminders (obj_kind, obj_id, user_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_task_reminders_std ON task_reminders (obj_kind, obj_id, user_id, kind, due_key) WHERE kind IN ('day', 'hour', 'due', 'overdue');
CREATE INDEX IF NOT EXISTS ix_task_reminders_pending ON task_reminders (remind_at) WHERE sent_at IS NULL AND kind = 'custom';
