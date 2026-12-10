-- Этап 3: доукомплектование в РФ привязывается к группе машин принятого КП, договору поставщика, НДС и датам поставки на объект.
ALTER TABLE local_options ADD COLUMN IF NOT EXISTS group_label VARCHAR(100) NOT NULL DEFAULT '';
ALTER TABLE local_options ADD COLUMN IF NOT EXISTS contract_id VARCHAR(36);
ALTER TABLE local_options ADD COLUMN IF NOT EXISTS vat_rate DOUBLE PRECISION;
ALTER TABLE local_options ADD COLUMN IF NOT EXISTS site_planned_on DATE;
ALTER TABLE local_options ADD COLUMN IF NOT EXISTS site_accepted_on DATE;
ALTER TABLE local_options ADD COLUMN IF NOT EXISTS late_exception JSONB NOT NULL DEFAULT '{}'::jsonb;
