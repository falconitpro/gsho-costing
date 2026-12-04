-- D-265: прочие контрагенты хозяйственной деятельности с группами (перевозчики, брокеры, подрядчики, аренда, банки, связь, госорганы…)
CREATE TABLE IF NOT EXISTS counterparties (
    id VARCHAR(36) PRIMARY KEY,
    "group" VARCHAR(32) NOT NULL DEFAULT 'other',
    name VARCHAR(255) NOT NULL,
    full_name TEXT NOT NULL DEFAULT '',
    inn VARCHAR(12) NOT NULL DEFAULT '',
    kpp VARCHAR(9) NOT NULL DEFAULT '',
    ogrn VARCHAR(15) NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    director VARCHAR(255) NOT NULL DEFAULT '',
    legal_status VARCHAR(32) NOT NULL DEFAULT '',
    okved VARCHAR(255) NOT NULL DEFAULT '',
    registry_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    registry_checked_at TIMESTAMPTZ,
    phone VARCHAR(64) NOT NULL DEFAULT '',
    email VARCHAR(255) NOT NULL DEFAULT '',
    website VARCHAR(255) NOT NULL DEFAULT '',
    bank_details JSONB NOT NULL DEFAULT '{}'::jsonb,
    comment TEXT NOT NULL DEFAULT '',
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_counterparties_group ON counterparties ("group");
CREATE UNIQUE INDEX IF NOT EXISTS uq_counterparties_inn ON counterparties (inn) WHERE inn <> '';
