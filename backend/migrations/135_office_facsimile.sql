-- D-338: факсимиле подписанта (изображение — в хранилище сервера, здесь — реквизиты файла) и история его изменений.
ALTER TABLE office_signers ADD COLUMN IF NOT EXISTS facsimile JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE office_signers ADD COLUMN IF NOT EXISTS history JSONB NOT NULL DEFAULT '[]'::jsonb;
