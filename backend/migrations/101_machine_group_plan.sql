-- Оперативный план не является новой редакцией клиентского КП.
ALTER TABLE deals ADD COLUMN IF NOT EXISTS machine_group_plan JSONB;
