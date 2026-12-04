-- 079 (D-259): «Парк техники», этап 3 — регламент ТО по календарю и моточасам, состав машины (узлы с серийными номерами,
-- исходная и текущая комплектация, замены). Утверждённый план владельца 04.12.2026 (предложение «Парк техники» v1, разделы 6.2, 6.3).
BEGIN;
ALTER TABLE maintenance_kits ADD COLUMN IF NOT EXISTS interval_months INTEGER;
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS kit_id VARCHAR(36) REFERENCES maintenance_kits(id);

CREATE TABLE IF NOT EXISTS machine_components (
    id VARCHAR(36) PRIMARY KEY,
    machine_id VARCHAR(36) NOT NULL REFERENCES client_machines(id) ON DELETE CASCADE,
    name VARCHAR(200) NOT NULL,
    position VARCHAR(120) NOT NULL DEFAULT '',
    part_number VARCHAR(120) NOT NULL DEFAULT '',
    serial VARCHAR(120) NOT NULL DEFAULT '',
    manufacturer VARCHAR(120) NOT NULL DEFAULT '',
    original BOOLEAN NOT NULL DEFAULT TRUE,
    installed_on DATE,
    installed_hours DOUBLE PRECISION,
    removed_on DATE,
    removed_hours DOUBLE PRECISION,
    removal_reason TEXT NOT NULL DEFAULT '',
    replaced_by_id VARCHAR(36) REFERENCES machine_components(id),
    case_id VARCHAR(36) REFERENCES warranty_cases(id),
    comment TEXT NOT NULL DEFAULT '',
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_machine_components_machine_id ON machine_components (machine_id);
COMMIT;
