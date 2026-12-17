-- 131 (логистика, этап 5а): вкладка «Поставка» — данные рейса, вехи, документы, машины, места и счета в партии.
-- Аддитивно, повторный запуск безопасен. Существующие партии получают пустой объект.
BEGIN;

ALTER TABLE batches ADD COLUMN IF NOT EXISTS delivery JSONB NOT NULL DEFAULT '{}'::jsonb;

COMMIT;
