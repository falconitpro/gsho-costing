-- Старые комплектные цены остаются без изменений.
ALTER TABLE variants ADD COLUMN IF NOT EXISTS model_prices JSONB;
