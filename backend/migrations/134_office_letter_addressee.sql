-- D-337: письмо на бланке — адресат «кому» (дательный падеж) и необязательный исполнитель внизу страницы.
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS to_position VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS to_name VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS letter_executor_id VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL;
