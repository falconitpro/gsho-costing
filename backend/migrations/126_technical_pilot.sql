BEGIN;
CREATE TABLE IF NOT EXISTS technical_pilot (
    position_id varchar(36) PRIMARY KEY REFERENCES positions(id) ON DELETE CASCADE,
    revision integer NOT NULL,
    actor varchar(36) NOT NULL,
    ticket varchar(36) NOT NULL,
    state varchar(20) NOT NULL,
    result jsonb NOT NULL DEFAULT '{}',
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_technical_pilot_pending ON technical_pilot(at) WHERE state='pending';
COMMIT;
