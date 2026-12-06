-- D-299: журнал писем на tasks@dobrov.pro (задачи из писем в разделе «Задачи»)
CREATE TABLE IF NOT EXISTS work_task_inbound (
    id VARCHAR(36) PRIMARY KEY,
    message_id VARCHAR(500) NOT NULL UNIQUE,
    sender VARCHAR(320) NOT NULL DEFAULT '',
    subject VARCHAR(500) NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'created',
    reason VARCHAR(500) NOT NULL DEFAULT '',
    task_id VARCHAR(36),
    at TIMESTAMPTZ NOT NULL DEFAULT now()
);
