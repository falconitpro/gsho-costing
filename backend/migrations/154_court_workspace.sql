CREATE TABLE IF NOT EXISTS court_records (
    id varchar(36) PRIMARY KEY, case_id varchar(36) NOT NULL REFERENCES court_cases(id),
    author varchar(36) NOT NULL, kind varchar(24) NOT NULL, version integer NOT NULL,
    state varchar(32) NOT NULL, data jsonb NOT NULL, journal jsonb NOT NULL,
    transaction_id varchar(36) UNIQUE REFERENCES finance_transactions(id),
    control_id varchar(36) REFERENCES court_entries(id), office_id varchar(36),
    created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_court_records_case_id ON court_records(case_id);
