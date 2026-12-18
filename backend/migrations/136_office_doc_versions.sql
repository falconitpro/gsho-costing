-- D-339: версии документов Канцелярии (исходящие, приказы, распоряжения, служебные записки, внутренние):
-- номер сохраняется, к нему добавляется «/N»; старые версии остаются в журнале со статусом «заменено» или действуют (дополнение).
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS version_of_id VARCHAR(36);
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS prev_version_id VARCHAR(36);
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS version_mode VARCHAR(16) NOT NULL DEFAULT '';
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS version_reason TEXT NOT NULL DEFAULT '';
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS superseded_by_id VARCHAR(36);
CREATE INDEX IF NOT EXISTS ix_office_docs_version_of_id ON office_docs (version_of_id);
DROP INDEX IF EXISTS uq_office_docs_number;
CREATE UNIQUE INDEX IF NOT EXISTS uq_office_docs_number ON office_docs (entity_id, journal, year, seq, version) WHERE seq IS NOT NULL;
