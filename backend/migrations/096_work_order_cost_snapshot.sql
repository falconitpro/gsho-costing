-- Оставляем закрытые ранее наряды без снимка. Текущие цены историческим фактом не являются.
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS cost_snapshot JSONB;
