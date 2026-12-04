-- D-264: основная картинка машины в каталоге (фото модели) — {path, name, size, by, at}
ALTER TABLE equipment_models ADD COLUMN IF NOT EXISTS main_image JSONB NOT NULL DEFAULT '{}'::jsonb;
