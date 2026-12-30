CREATE TABLE IF NOT EXISTS court_cases (
 id varchar(36) PRIMARY KEY, seq integer NOT NULL UNIQUE, revision integer NOT NULL,
 owner varchar(36) NOT NULL, card jsonb NOT NULL, history jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS court_entries (
 id varchar(36) PRIMARY KEY, case_id varchar(36) NOT NULL REFERENCES court_cases(id),
 kind varchar(24) NOT NULL, author varchar(36) NOT NULL, info jsonb NOT NULL,
 due timestamptz, closed boolean NOT NULL, sent jsonb NOT NULL, original bytea,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_court_entries_case_id ON court_entries(case_id);
CREATE INDEX IF NOT EXISTS ix_court_entries_due ON court_entries(due);
