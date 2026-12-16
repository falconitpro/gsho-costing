-- 129 (пакет 2 «Техники», CCXXV–CCXLIV): входящий пакет клиента — журнал чтения и вид запроса у версии,
-- исполнение машины у строки. Аддитивно, повторный запуск безопасен.
BEGIN;

ALTER TABLE client_requests ADD COLUMN IF NOT EXISTS analysis JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE client_request_items ADD COLUMN IF NOT EXISTS profile VARCHAR(32) NOT NULL DEFAULT '';

COMMIT;
