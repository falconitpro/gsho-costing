-- Старые сделки не пересчитываются. Пустое поле не означает принятие последнего КП.
ALTER TABLE deals ADD COLUMN IF NOT EXISTS accepted_kp JSONB;
ALTER TABLE deal_versions ADD COLUMN IF NOT EXISTS client_offer JSONB;
ALTER TABLE kp_revisions ADD COLUMN IF NOT EXISTS client_offer JSONB;
