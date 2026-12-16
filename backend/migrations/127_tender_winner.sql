-- 127 (D-329): итог торгов — победитель из цен конкурентов или вручную; марка и модель у цены конкурента; ИНН конкурента.
-- Аддитивно, повторный запуск безопасен. Существующие итоги и цены не меняются.
BEGIN;

ALTER TABLE competitors ADD COLUMN IF NOT EXISTS inn VARCHAR(12) NOT NULL DEFAULT '';
ALTER TABLE competitors ADD COLUMN IF NOT EXISTS kpp VARCHAR(9) NOT NULL DEFAULT '';
ALTER TABLE competitors ADD COLUMN IF NOT EXISTS ogrn VARCHAR(15) NOT NULL DEFAULT '';
ALTER TABLE competitors ADD COLUMN IF NOT EXISTS full_name VARCHAR(1000) NOT NULL DEFAULT '';
ALTER TABLE competitors ADD COLUMN IF NOT EXISTS registry_data JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE competitors ADD COLUMN IF NOT EXISTS registry_checked_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS ix_competitors_inn ON competitors (inn);

ALTER TABLE competitor_offers ADD COLUMN IF NOT EXISTS brand VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE competitor_offers ADD COLUMN IF NOT EXISTS model VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE competitor_offers ADD COLUMN IF NOT EXISTS equipment_model_id VARCHAR(36) REFERENCES equipment_models (id);
ALTER TABLE competitor_offers ADD COLUMN IF NOT EXISTS other_model_id VARCHAR(36) REFERENCES other_machine_models (id);

ALTER TABLE deals ADD COLUMN IF NOT EXISTS winner JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE deal_lost_lines ADD COLUMN IF NOT EXISTS winner JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMIT;
