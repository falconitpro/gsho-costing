-- D-355: сделка ГШО создаётся только с типом каталога или с типом, который ждёт решения ЗГД. Прежние сделки не меняются (NULL).
ALTER TABLE deals ADD COLUMN IF NOT EXISTS machine_type_id varchar(36) REFERENCES machine_types(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_deals_machine_type_id ON deals(machine_type_id);
