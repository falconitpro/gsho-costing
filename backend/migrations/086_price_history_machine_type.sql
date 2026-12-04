-- D-270: история цен завода и цен клиентам — по модели и наименованию машины
ALTER TABLE factory_price_history ADD COLUMN IF NOT EXISTS machine_type VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE client_price_history ADD COLUMN IF NOT EXISTS machine_type VARCHAR(255) NOT NULL DEFAULT '';
-- заполнение по прежним записям: наименование позиции той же сделки с тем же заводом и моделью
UPDATE factory_price_history h SET machine_type = p.machine_type
  FROM positions p
 WHERE h.machine_type = '' AND h.deal_id IS NOT NULL AND p.deal_id = h.deal_id AND p.factory_id = h.factory_id AND p.model = h.model AND p.machine_type <> '';
UPDATE client_price_history h SET machine_type = p.machine_type
  FROM positions p
 WHERE h.machine_type = '' AND p.deal_id = h.deal_id AND p.model = h.model AND p.machine_type <> ''
   AND (h.factory_id IS NULL OR p.factory_id = h.factory_id);
-- без сделки (прайс-лист каталога): наименование модели каталога, если у завода такая модель одна
UPDATE factory_price_history h SET machine_type = m.machine_type
  FROM equipment_models m
 WHERE h.machine_type = '' AND m.factory_id = h.factory_id AND m.model = h.model AND m.machine_type <> ''
   AND (SELECT count(*) FROM equipment_models m2 WHERE m2.factory_id = h.factory_id AND m2.model = h.model) = 1;
