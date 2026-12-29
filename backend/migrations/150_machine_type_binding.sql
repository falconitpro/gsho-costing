-- D-352: тип машины позиции — только из каталога, по ID; новые типы и смену после начала работ согласует ЗГД.
-- Прежние позиции не меняются: у них type_from_catalog = false, расхождения показывает отчёт.
ALTER TABLE positions ADD COLUMN IF NOT EXISTS machine_type_id varchar(36) REFERENCES machine_types(id);
ALTER TABLE positions ADD COLUMN IF NOT EXISTS client_type_text text NOT NULL DEFAULT '';
ALTER TABLE positions ADD COLUMN IF NOT EXISTS type_from_catalog boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS ix_positions_machine_type_id ON positions(machine_type_id);
CREATE TABLE IF NOT EXISTS machine_type_requests (
 id varchar(36) PRIMARY KEY,
 kind varchar(8) NOT NULL DEFAULT 'new',
 status varchar(16) NOT NULL DEFAULT 'pending',
 deal_id varchar(36) REFERENCES deals(id) ON DELETE CASCADE,
 position_id varchar(36) REFERENCES positions(id) ON DELETE SET NULL,
 type_id varchar(36) REFERENCES machine_types(id) ON DELETE SET NULL,
 from_type varchar(255) NOT NULL DEFAULT '',
 name varchar(255) NOT NULL,
 section_id varchar(36) REFERENCES machine_sections(id),
 purpose text NOT NULL DEFAULT '',
 justification text NOT NULL DEFAULT '',
 attachment_id varchar(36) REFERENCES attachments(id) ON DELETE SET NULL,
 comment text NOT NULL DEFAULT '',
 result varchar(255) NOT NULL DEFAULT '',
 requested_by varchar(36) REFERENCES users(id),
 decided_by varchar(36) REFERENCES users(id),
 decided_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_machine_type_requests_deal_id ON machine_type_requests(deal_id);
CREATE INDEX IF NOT EXISTS ix_machine_type_requests_status ON machine_type_requests(status);
-- типы, которые уже ждали утверждения, попадают в тот же список ЗГД
INSERT INTO machine_type_requests(id, kind, status, type_id, name, section_id, requested_by)
SELECT gen_random_uuid()::text, 'new', 'pending', t.id, t.name, t.section_id, t.proposed_by FROM machine_types t
WHERE t.status = 'pending' AND NOT EXISTS (SELECT 1 FROM machine_type_requests r WHERE r.type_id = t.id);
