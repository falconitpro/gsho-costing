-- Ресурс сервиса по позиции: NULL — как в сделке, 0 — сервис для позиции не требуется.
ALTER TABLE positions ADD COLUMN IF NOT EXISTS service_hours DOUBLE PRECISION;
