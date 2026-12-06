-- D-298: раздел «Задачи» — перенос задачника «Задачи и поручения» (задачи, комментарии, файлы)
CREATE TABLE IF NOT EXISTS work_tasks (
    id VARCHAR(36) PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE,
    title VARCHAR(500) NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    author_id VARCHAR(36) NOT NULL REFERENCES users(id),
    assignee_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    watcher_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    project VARCHAR(255) NOT NULL DEFAULT '',
    priority VARCHAR(16) NOT NULL DEFAULT 'medium',
    status VARCHAR(16) NOT NULL DEFAULT 'new',
    due_on DATE,
    first_due_on DATE,
    postpone_count INTEGER NOT NULL DEFAULT 0,
    completed_at TIMESTAMPTZ,
    estimate_minutes INTEGER,
    deal_id VARCHAR(36) REFERENCES deals(id) ON DELETE SET NULL,
    legacy_id INTEGER UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_work_tasks_author_id ON work_tasks (author_id);
CREATE INDEX IF NOT EXISTS ix_work_tasks_status ON work_tasks (status);
CREATE INDEX IF NOT EXISTS ix_work_tasks_deal_id ON work_tasks (deal_id);
CREATE INDEX IF NOT EXISTS ix_work_tasks_assignees ON work_tasks USING gin (assignee_ids);
CREATE TABLE IF NOT EXISTS work_task_comments (
    id VARCHAR(36) PRIMARY KEY,
    task_id VARCHAR(36) NOT NULL REFERENCES work_tasks(id) ON DELETE CASCADE,
    author_id VARCHAR(36),
    author_label VARCHAR(128) NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    legacy_id INTEGER UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_work_task_comments_task_id ON work_task_comments (task_id);
CREATE TABLE IF NOT EXISTS work_task_files (
    id VARCHAR(36) PRIMARY KEY,
    task_id VARCHAR(36) NOT NULL REFERENCES work_tasks(id) ON DELETE CASCADE,
    file_name VARCHAR(255) NOT NULL,
    storage_path VARCHAR(1024) NOT NULL,
    sha256 VARCHAR(64) NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    content_type VARCHAR(200) NOT NULL DEFAULT '',
    scan_status VARCHAR(24) NOT NULL DEFAULT 'clean',
    uploaded_by VARCHAR(36),
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    removed_at TIMESTAMPTZ,
    legacy_id INTEGER UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_work_task_files_task_id ON work_task_files (task_id);
