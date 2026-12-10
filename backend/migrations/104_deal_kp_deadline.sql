-- Срок приёма КП клиентом (тендер): время окончания приёма, площадка / способ подачи, номер закупки.
ALTER TABLE deals ADD COLUMN IF NOT EXISTS kp_due_time VARCHAR(5) NOT NULL DEFAULT '';
ALTER TABLE deals ADD COLUMN IF NOT EXISTS tender_platform VARCHAR(255) NOT NULL DEFAULT '';
ALTER TABLE deals ADD COLUMN IF NOT EXISTS tender_number VARCHAR(128) NOT NULL DEFAULT '';
