-- 111 (D-318, этап 5в): замечания юриста по документам клиента — ответственный, критичность, срок, ответ и закрытие.
BEGIN;

CREATE TABLE IF NOT EXISTS legal_remarks (
    id VARCHAR(36) PRIMARY KEY,
    deal_id VARCHAR(36) NOT NULL REFERENCES deals(id),
    no INTEGER NOT NULL DEFAULT 1,
    package_id VARCHAR(36),
    rule VARCHAR(64) NOT NULL DEFAULT '',
    clause VARCHAR(255) NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    proposal TEXT NOT NULL DEFAULT '',
    severity VARCHAR(16) NOT NULL DEFAULT 'major',
    owner_role VARCHAR(32) NOT NULL DEFAULT 'lawyer',
    owner_id VARCHAR(36) REFERENCES users(id),
    due DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'open',
    answer TEXT NOT NULL DEFAULT '',
    answered_by VARCHAR(36) REFERENCES users(id),
    answered_at TIMESTAMPTZ,
    resolution TEXT NOT NULL DEFAULT '',
    closed_by VARCHAR(36) REFERENCES users(id),
    closed_at TIMESTAMPTZ,
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_legal_remarks_deal_id ON legal_remarks (deal_id);

COMMIT;
