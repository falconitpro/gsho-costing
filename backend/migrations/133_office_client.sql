-- D-336: письмо канцелярии привязано к клиенту и контакту клиента.
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS client_id VARCHAR(36) REFERENCES clients(id) ON DELETE SET NULL;
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS contact_id VARCHAR(36) REFERENCES client_contacts(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_office_docs_client_id ON office_docs (client_id);
