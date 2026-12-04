-- D-271: сервисные работы по договору из юридического реестра: ставки нормо-часа и сроки реакции из договора
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS service_terms JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE service_requests ADD COLUMN IF NOT EXISTS contract_id VARCHAR(36);
ALTER TABLE service_requests ADD COLUMN IF NOT EXISTS contract_sla_code VARCHAR(32) NOT NULL DEFAULT '';
ALTER TABLE service_requests ADD COLUMN IF NOT EXISTS sla_notified JSONB NOT NULL DEFAULT '[]'::jsonb;
CREATE INDEX IF NOT EXISTS ix_service_requests_contract_id ON service_requests (contract_id);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS contract_id VARCHAR(36);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS rate_code VARCHAR(32) NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS ix_work_orders_contract_id ON work_orders (contract_id);
