-- Реквизиты «На № … от …» исходящего письма, независимо от номера регистрации входящего.
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS ref_number VARCHAR(64) NOT NULL DEFAULT '';
ALTER TABLE office_docs ADD COLUMN IF NOT EXISTS ref_date DATE;
