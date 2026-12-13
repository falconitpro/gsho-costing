-- Реквизиты печатной формы фиксируются отдельно для каждой новой редакции ЗИП.
ALTER TABLE part_kps ADD COLUMN IF NOT EXISTS kp_people jsonb;
