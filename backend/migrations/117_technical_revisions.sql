BEGIN;
CREATE TABLE IF NOT EXISTS technical_revisions (
    position_id varchar(36) NOT NULL REFERENCES positions(id) ON DELETE CASCADE,
    revision integer NOT NULL, actor varchar(36) NOT NULL, author text NOT NULL,
    action varchar(32) NOT NULL, at timestamptz NOT NULL DEFAULT now(),
    snapshot jsonb NOT NULL, PRIMARY KEY (position_id, revision)
);
CREATE TABLE IF NOT EXISTS technical_sites (
    factory_id varchar(36) PRIMARY KEY REFERENCES factories(id) ON DELETE CASCADE,
    country text NOT NULL, address text NOT NULL, approved_by varchar(36) NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);
COMMIT;
