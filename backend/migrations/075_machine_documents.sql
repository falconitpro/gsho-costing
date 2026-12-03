-- 075 (D-242): документы конкретной машины по заводскому номеру (каталог запчастей, паспорт, руководство…)
-- и диапазон заводских номеров у документа модели.
BEGIN;
CREATE TABLE IF NOT EXISTS machine_documents (
    id VARCHAR(36) PRIMARY KEY,
    machine_id VARCHAR(36) NOT NULL REFERENCES client_machines(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL,
    title VARCHAR(255) NOT NULL DEFAULT '',
    language VARCHAR(8) NOT NULL DEFAULT 'ru',
    version VARCHAR(64) NOT NULL DEFAULT '',
    serial VARCHAR(128) NOT NULL DEFAULT '',
    file_name VARCHAR(255) NOT NULL,
    storage_path VARCHAR(1024) NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    comment TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    uploaded_by VARCHAR(36) REFERENCES users(id),
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_machine_documents_machine_id ON machine_documents (machine_id);
ALTER TABLE model_documents ADD COLUMN IF NOT EXISTS serial_from VARCHAR(64) NOT NULL DEFAULT '';
ALTER TABLE model_documents ADD COLUMN IF NOT EXISTS serial_to VARCHAR(64) NOT NULL DEFAULT '';
COMMIT;
