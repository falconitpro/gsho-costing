CREATE TABLE IF NOT EXISTS court_feed (
    id varchar(36) PRIMARY KEY, case_id varchar(36) NOT NULL REFERENCES court_cases(id),
    author varchar(36) NOT NULL, kind varchar(16) NOT NULL, origin varchar(128) NOT NULL,
    state varchar(32) NOT NULL, revision integer NOT NULL, data jsonb NOT NULL,
    next_check timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_court_feed_origin UNIQUE(case_id, kind, origin)
);
CREATE INDEX IF NOT EXISTS ix_court_feed_case_id ON court_feed(case_id);
CREATE INDEX IF NOT EXISTS ix_court_feed_next_check ON court_feed(next_check);
