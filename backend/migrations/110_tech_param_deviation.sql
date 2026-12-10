-- 110 (D-317, этап 5б): решение по отклонению ответа завода от требования заказчика в строке таблицы позиции.
BEGIN;

ALTER TABLE position_tech_params ADD COLUMN IF NOT EXISTS deviation JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMIT;
