-- D-269: модель каталога = завод + наименование (назначение) машины + модель; документы позиции сделки — не документы модели
ALTER TABLE equipment_models DROP CONSTRAINT IF EXISTS uq_factory_model;
ALTER TABLE equipment_models ADD CONSTRAINT uq_factory_type_model UNIQUE (factory_id, machine_type, model);
ALTER TABLE model_documents ALTER COLUMN model_id DROP NOT NULL;
ALTER TABLE model_documents ADD COLUMN IF NOT EXISTS position_id VARCHAR(36);
CREATE INDEX IF NOT EXISTS ix_model_documents_position_id ON model_documents (position_id);
