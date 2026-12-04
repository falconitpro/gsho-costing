-- D-273: склад и финансы сервиса — резерв запчастей под наряд, факт к списанию
CREATE TABLE IF NOT EXISTS service_part_reservations (
    id VARCHAR(36) PRIMARY KEY,
    part_id VARCHAR(36) NOT NULL REFERENCES parts(id),
    warehouse_id VARCHAR(36) NOT NULL REFERENCES warehouses(id),
    work_order_id VARCHAR(36) NOT NULL REFERENCES work_orders(id) ON DELETE CASCADE,
    estimate_line_id VARCHAR(36),
    qty DOUBLE PRECISION NOT NULL,
    released_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_service_part_reservations_part_id ON service_part_reservations (part_id);
CREATE INDEX IF NOT EXISTS ix_service_part_reservations_warehouse_id ON service_part_reservations (warehouse_id);
CREATE INDEX IF NOT EXISTS ix_service_part_reservations_work_order_id ON service_part_reservations (work_order_id);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS parts_used JSONB NOT NULL DEFAULT '{}'::jsonb;
