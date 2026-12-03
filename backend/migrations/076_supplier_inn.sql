-- 076 (D-244): российский поставщик — ИНН, КПП, ОГРН (заполняются по ИНН из ЕГРЮЛ/ЕГРИП, как у клиентов).
BEGIN;
ALTER TABLE factories ADD COLUMN IF NOT EXISTS inn VARCHAR(12) NOT NULL DEFAULT '';
ALTER TABLE factories ADD COLUMN IF NOT EXISTS kpp VARCHAR(9) NOT NULL DEFAULT '';
ALTER TABLE factories ADD COLUMN IF NOT EXISTS ogrn VARCHAR(15) NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS ix_factories_inn ON factories (inn) WHERE inn <> '';
COMMIT;
