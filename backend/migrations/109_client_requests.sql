-- 109 (D-316, этап 5а): запрос клиента — версии ТЗ, проверяемый список машин и источник требований в таблице позиции.
BEGIN;

CREATE TABLE IF NOT EXISTS client_requests (
    id VARCHAR(36) PRIMARY KEY,
    deal_id VARCHAR(36) NOT NULL REFERENCES deals(id),
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    files JSONB NOT NULL DEFAULT '[]'::jsonb,
    unread JSONB NOT NULL DEFAULT '[]'::jsonb,
    conflicts JSONB NOT NULL DEFAULT '[]'::jsonb,
    changes JSONB NOT NULL DEFAULT '[]'::jsonb,
    total_qty INTEGER,
    total_quote TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    model VARCHAR(64) NOT NULL DEFAULT '',
    incomplete_ack_by VARCHAR(36) REFERENCES users(id),
    needs_approval BOOLEAN NOT NULL DEFAULT TRUE,
    submitted_by VARCHAR(36) REFERENCES users(id),
    submitted_at TIMESTAMPTZ,
    confirmed_by VARCHAR(36) REFERENCES users(id),
    confirmed_at TIMESTAMPTZ,
    return_comment TEXT NOT NULL DEFAULT '',
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_client_request_version UNIQUE (deal_id, version)
);
CREATE INDEX IF NOT EXISTS ix_client_requests_deal_id ON client_requests (deal_id);

CREATE TABLE IF NOT EXISTS client_request_items (
    id VARCHAR(36) PRIMARY KEY,
    request_id VARCHAR(36) NOT NULL REFERENCES client_requests(id) ON DELETE CASCADE,
    no INTEGER NOT NULL DEFAULT 1,
    client_text TEXT NOT NULL DEFAULT '',
    machine_type VARCHAR(255) NOT NULL DEFAULT '',
    proposed_model VARCHAR(255) NOT NULL DEFAULT '',
    qty INTEGER,
    site VARCHAR(255) NOT NULL DEFAULT '',
    source JSONB NOT NULL DEFAULT '{}'::jsonb,
    flags JSONB NOT NULL DEFAULT '[]'::jsonb,
    requirements JSONB NOT NULL DEFAULT '[]'::jsonb,
    removed BOOLEAN NOT NULL DEFAULT FALSE,
    position_id VARCHAR(36) REFERENCES positions(id),
    origin_item_id VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_client_request_items_request_id ON client_request_items (request_id);

ALTER TABLE position_tech_params ADD COLUMN IF NOT EXISTS source_ref JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMIT;
