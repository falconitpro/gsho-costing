-- 128 (D-330): оборудование конкурентов в каталоге и вкладка «Конкуренты» в юридическом блоке.
-- Модели других производителей (техника клиентов и конкурентов) — вид по классификатору типов машин.
-- Аддитивно, повторный запуск безопасен.
BEGIN;

ALTER TABLE other_machine_models ADD COLUMN IF NOT EXISTS machine_type_id VARCHAR(36) REFERENCES machine_types(id);
CREATE INDEX IF NOT EXISTS ix_other_machine_models_machine_type_id ON other_machine_models (machine_type_id);

-- прежний текстовый тип — в вид классификатора, если название совпало
UPDATE other_machine_models o SET machine_type_id = t.id
  FROM machine_types t
 WHERE o.machine_type_id IS NULL AND o.machine_type <> '' AND lower(t.name) = lower(o.machine_type);

COMMIT;
