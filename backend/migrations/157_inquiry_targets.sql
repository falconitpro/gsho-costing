CREATE TABLE IF NOT EXISTS inquiry_targets (
    id varchar(36) PRIMARY KEY, data jsonb NOT NULL, revision integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
