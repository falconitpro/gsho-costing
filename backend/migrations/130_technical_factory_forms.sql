CREATE TABLE IF NOT EXISTS technical_factory_forms (
    position_id varchar(36) REFERENCES positions(id) ON DELETE CASCADE,
    revision integer NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    digest varchar(64) UNIQUE,
    expires timestamptz,
    response bytea,
    events jsonb NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (position_id, revision)
);
