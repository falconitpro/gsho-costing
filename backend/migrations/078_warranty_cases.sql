-- 078 (D-258): гарантийный случай — процесс от обращения клиента до закрытия (предложение «Парк техники» v1, раздел 5;
-- утверждено владельцем 04.12.2026). Претензия заводу, наряды и обращения привязываются к случаю; переписка — записи ленты машины
-- с адресатами (кто, кому, копия, тема, входящее/исходящее).
BEGIN;
CREATE TABLE IF NOT EXISTS warranty_cases (
    id VARCHAR(36) PRIMARY KEY,
    number VARCHAR(32) NOT NULL UNIQUE,
    machine_id VARCHAR(36) NOT NULL REFERENCES client_machines(id) ON DELETE CASCADE,
    client_id VARCHAR(36) REFERENCES clients(id),
    site_id VARCHAR(36) REFERENCES client_sites(id),
    contact_name VARCHAR(200) NOT NULL DEFAULT '',
    contact_phone VARCHAR(64) NOT NULL DEFAULT '',
    found_on DATE,
    reported_on DATE,
    hours DOUBLE PRECISION,
    conditions TEXT NOT NULL DEFAULT '',
    component VARCHAR(200) NOT NULL DEFAULT '',
    symptom TEXT NOT NULL DEFAULT '',
    fault_code VARCHAR(64) NOT NULL DEFAULT '',
    cause TEXT NOT NULL DEFAULT '',
    stage VARCHAR(20) NOT NULL DEFAULT 'reported',
    decision VARCHAR(16) NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    remedy VARCHAR(16) NOT NULL DEFAULT '',
    remedy_note TEXT NOT NULL DEFAULT '',
    factory_ref VARCHAR(64) NOT NULL DEFAULT '',
    responsible_id VARCHAR(36) REFERENCES users(id),
    costs JSON NOT NULL DEFAULT '[]',
    closed_at TIMESTAMPTZ,
    close_reason TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL DEFAULT '',
    client_act BOOLEAN NOT NULL DEFAULT FALSE,
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_warranty_cases_machine_id ON warranty_cases (machine_id);
ALTER TABLE warranty_claims ADD COLUMN IF NOT EXISTS case_id VARCHAR(36) REFERENCES warranty_cases(id);
ALTER TABLE work_orders ADD COLUMN IF NOT EXISTS warranty_case_id VARCHAR(36) REFERENCES warranty_cases(id);
ALTER TABLE service_requests ADD COLUMN IF NOT EXISTS warranty_case_id VARCHAR(36) REFERENCES warranty_cases(id);
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS case_id VARCHAR(36) REFERENCES warranty_cases(id);
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS direction VARCHAR(8) NOT NULL DEFAULT '';
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS sender VARCHAR(300) NOT NULL DEFAULT '';
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS to_addr VARCHAR(500) NOT NULL DEFAULT '';
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS cc_addr VARCHAR(500) NOT NULL DEFAULT '';
ALTER TABLE machine_events ADD COLUMN IF NOT EXISTS subject VARCHAR(300) NOT NULL DEFAULT '';
COMMIT;
