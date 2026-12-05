-- D-293: документы компаний группы (учредительные, регистрационные, лицензии, дилерские сертификаты, свидетельства) с историей редакций
CREATE TABLE IF NOT EXISTS entity_documents (
    id VARCHAR(36) PRIMARY KEY,
    entity_id VARCHAR(36) NOT NULL REFERENCES legal_entities(id) ON DELETE CASCADE,
    kind VARCHAR(24) NOT NULL,
    title VARCHAR(255) NOT NULL DEFAULT '',
    number VARCHAR(128) NOT NULL DEFAULT '',
    issuer VARCHAR(255) NOT NULL DEFAULT '',
    issued_on DATE,
    valid_until DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'current',
    prev_id VARCHAR(36),
    file_name VARCHAR(255) NOT NULL,
    storage_path VARCHAR(1024) NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    comment TEXT NOT NULL DEFAULT '',
    expiry_notified_on DATE,
    uploaded_by VARCHAR(36),
    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_entity_documents_entity_id ON entity_documents (entity_id);
