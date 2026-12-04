-- 077 (D-257): паспорт машины парка — дата поставки, два гарантийных срока (клиенту и от завода) и лента событий машины.
-- Гарантия по умолчанию — решение владельца 04.12.2026: 12 месяцев от даты поставки или от ввода в эксплуатацию, может быть
-- ограничена моточасами; гарантия завода по умолчанию совпадает с гарантией клиенту, но может отличаться.
BEGIN;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS delivered_on DATE;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_basis VARCHAR(16) NOT NULL DEFAULT 'delivery';
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_months INTEGER DEFAULT 12;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_hours DOUBLE PRECISION;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS fw_same BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS fw_basis VARCHAR(16) NOT NULL DEFAULT 'delivery';
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS fw_months INTEGER DEFAULT 12;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS fw_hours DOUBLE PRECISION;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS fw_until DATE;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS factory_id VARCHAR(36) REFERENCES factories(id);
-- из предложения владельца «Парк техники» v1 (утверждено 04.12): ответственный, статус эксплуатации, подтверждение гарантии,
-- источник сведений (задел и для будущего импорта из Excel — data_source = 'import')
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS responsible_id VARCHAR(36) REFERENCES users(id);
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS op_status VARCHAR(16) NOT NULL DEFAULT 'unknown';
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_confirmed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_confirmed_by VARCHAR(36) REFERENCES users(id);
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_confirmed_at TIMESTAMPTZ;
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS warranty_doc VARCHAR(300) NOT NULL DEFAULT '';
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS data_source VARCHAR(16) NOT NULL DEFAULT 'manual';
ALTER TABLE client_machines ADD COLUMN IF NOT EXISTS year_made INTEGER;

CREATE TABLE IF NOT EXISTS machine_events (
    id VARCHAR(36) PRIMARY KEY,
    machine_id VARCHAR(36) NOT NULL REFERENCES client_machines(id) ON DELETE CASCADE,
    "on" DATE NOT NULL,
    kind VARCHAR(24) NOT NULL,
    title VARCHAR(300) NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    party VARCHAR(16) NOT NULL DEFAULT '',
    hours DOUBLE PRECISION,
    files JSON NOT NULL DEFAULT '[]',
    author_id VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    voided_at TIMESTAMPTZ,
    voided_by VARCHAR(36) REFERENCES users(id),
    void_reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_machine_events_machine_on ON machine_events (machine_id, "on");
COMMIT;
