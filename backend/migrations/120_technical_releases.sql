BEGIN;
CREATE TABLE IF NOT EXISTS technical_releases (
    id varchar(36) PRIMARY KEY,
    deal_id varchar(36) NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
    stamp varchar(64) NOT NULL,
    author text NOT NULL, at timestamptz NOT NULL DEFAULT now(),
    info jsonb NOT NULL, content bytea NOT NULL,
    CONSTRAINT uq_technical_release UNIQUE (deal_id, stamp)
);
COMMIT;
