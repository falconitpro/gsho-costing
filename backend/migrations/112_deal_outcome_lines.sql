-- 112 (D-320, этап 6а): итог сделки — частичная победа (проигранные позиции внутри сделки), причины по справочнику, конкурент.
BEGIN;

ALTER TABLE deals ADD COLUMN IF NOT EXISTS outcome_partial BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS outcome_codes JSONB NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS competitor VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE deals ADD COLUMN IF NOT EXISTS competitor_price NUMERIC(20, 6);
ALTER TABLE deals ADD COLUMN IF NOT EXISTS competitor_currency VARCHAR(3) NOT NULL DEFAULT '';
ALTER TABLE deals ADD COLUMN IF NOT EXISTS outcome_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS deal_lost_lines (
    id VARCHAR(36) PRIMARY KEY,
    deal_id VARCHAR(36) NOT NULL REFERENCES deals(id),
    request_item_id VARCHAR(36),
    position_id VARCHAR(36),
    name VARCHAR(512) NOT NULL DEFAULT '',
    qty INTEGER NOT NULL DEFAULT 1,
    reason_code VARCHAR(32) NOT NULL DEFAULT 'other',
    reason TEXT NOT NULL DEFAULT '',
    competitor VARCHAR(255) NOT NULL DEFAULT '',
    competitor_price NUMERIC(20, 6),
    currency VARCHAR(3) NOT NULL DEFAULT '',
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_deal_lost_lines_deal_id ON deal_lost_lines (deal_id);

COMMIT;
